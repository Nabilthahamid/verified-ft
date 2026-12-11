"use strict";
// Runs INSIDE a real VS Code window (started by e2e/run.py). It runs the extension's real commands and answers
// its pop-ups the way a user would.
const vscode = require("vscode");
const fs = require("fs");
const os = require("os");
const path = require("path");
const cp = require("child_process");

const SERVER = process.env.VFT_E2E_SERVER;
const TOKEN = fs.readFileSync(process.env.VFT_E2E_TOKEN_FILE, "utf8").trim();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [], messages = [], panels = [];
let answers = {};

// How many training or client processes are still alive.
const PS = "@(Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -match 'src.train.py|client.cli' }).Count";
const alive = () => Number(cp.execSync("powershell -NoProfile -EncodedCommand " + Buffer.from(PS, "utf16le").toString("base64"), { stdio: ["ignore", "pipe", "ignore"] }).toString().trim());

const api = async (url) => (await fetch(SERVER + url, { headers: { Authorization: "Bearer " + TOKEN } })).json();
const runs = () => api("/runs");
const stateOf = async (id) => (await runs()).find((r) => r.run_id === id).state;
async function until(what, fn, seconds) {
  const end = Date.now() + seconds * 1000;
  while (Date.now() < end) { const v = await fn(); if (v) return v; await sleep(1000); }
  throw new Error("timed out waiting for " + what);
}
function check(cond, text) { if (!cond) throw new Error(text); }

// Stand in for the user: every dialog the extension opens is answered here.
function fakeTheUser() {
  const w = vscode.window;
  w.showInputBox = async (o) => (/Server address/.test(o.prompt) ? SERVER : /token/i.test(o.prompt) ? answers.token : undefined);
  w.showOpenDialog = async () => (answers.folder ? [vscode.Uri.file(answers.folder)] : undefined);
  w.showQuickPick = async (items) => { answers.runList = items; return undefined; };
  const answer = (kind) => async (m, ...rest) => {
    const options = typeof rest[0] === "object" ? rest[0] : {};
    const buttons = rest.filter((x) => typeof x === "string");
    messages.push(`${kind}: ${m}${options.detail ? " | " + options.detail : ""}`);
    if (m === "Rules of use" && buttons.includes("I agree")) { answers.rulesShown = (answers.rulesShown || 0) + 1; return "I agree"; }
    if (m === "Train this project?") { answers.confirm = options.detail; return "Train"; }
    if (m === "outputs/ is not empty.") { answers.askedToClear = true; return "Delete them"; }
    if (m === "Cancel training?") return "Cancel training";
    if (buttons.includes("Open trace")) return "Open trace";
    return undefined;
  };
  w.showWarningMessage = answer("warning");
  w.showErrorMessage = answer("error");
  w.showInformationMessage = answer("info");
  w.createWebviewPanel = (type, title) => {
    const p = { title, send: null, visible: true, webview: { html: "", onDidReceiveMessage: (cb) => { p.send = cb; } }, onDidDispose: () => {} };
    panels.push(p);
    return p;
  };
}

async function step(name, fn) {
  const t0 = Date.now();
  try { await fn(); results.push({ name, ok: true, seconds: Math.round((Date.now() - t0) / 1000) }); }
  catch (e) { results.push({ name, ok: false, error: String((e && e.message) || e), messages: messages.slice(-6) }); }
  fs.writeFileSync(process.env.VFT_E2E_REPORT, JSON.stringify({ results }, null, 1));
}

async function trainAndWaitForRun() {
  const before = (await runs()).length;
  await vscode.commands.executeCommand("verifiedFt.train");
  return until("a new run", async () => { const r = await runs(); return r.length > before && r[r.length - 1]; }, 120);
}

exports.run = async function () {
  fakeTheUser();
  const project = vscode.workspace.workspaceFolders[0].uri.fsPath;
  let first;

  await step("the extension activates and has its commands", async () => {
    const ext = vscode.extensions.getExtension("verified-ft.verified-ft");
    check(ext, "extension not found");
    await ext.activate();
    const cmds = await vscode.commands.getCommands(true);
    for (const c of ["train", "cancel", "newProject", "setup", "runs", "rules"]) check(cmds.includes("verifiedFt." + c), "missing command " + c);
    await vscode.commands.executeCommand("verifiedFt.panel.focus");
  });

  await step("Set server and token saves them", async () => {
    answers.token = TOKEN;
    await vscode.commands.executeCommand("verifiedFt.setup");
    check(messages.some((m) => m.includes("server and token saved")), "no 'saved' message");
  });

  await step("Train shows the rules once, then locks, trains and uploads", async () => {
    first = await trainAndWaitForRun();
    await until("finished", async () => (await stateOf(first.run_id)) === "finished", 300);
    check(answers.rulesShown === 1, "rules shown " + answers.rulesShown + " times");
    check(/will be locked and sent/.test(answers.confirm || ""), "the file list was not shown before Train");
    await until("results in the project", async () => fs.existsSync(path.join(project, "outputs", "final", "adapter.safetensors")), 30);
  });

  await step("the trace view shows the run, and Submit gives accept (replay in the jail)", async () => {
    const p = await until("the trace panel", async () => panels.find((x) => x.send && x.webview.html.includes("Submit for replay")), 60);
    await p.send({ action: "submit" });
    await until("a verdict", async () => ["verdict", "checker_failed"].includes(await stateOf(first.run_id)), 400);
    const t = await api(`/runs/${first.run_id}/trace`);
    check(t.summary.verdicts[0].result === "accept", "verdict: " + JSON.stringify(t.summary.verdicts));
    check(t.summary.dataset_label === "processed_by_locked_code", "label: " + t.summary.dataset_label);
    await p.send({ action: "refresh" });
    await until("the verdict in the view", async () => p.webview.html.includes("Verdict") && p.webview.html.includes("accept"), 30);
  });

  await step("a broken structure is listed and nothing is started", async () => {
    const file = path.join(project, "requirements.txt");
    const text = fs.readFileSync(file);
    fs.rmSync(file);
    fs.rmSync(path.join(project, "outputs"), { recursive: true, force: true });
    const before = (await runs()).length;
    messages.length = 0;
    await vscode.commands.executeCommand("verifiedFt.train");
    fs.writeFileSync(file, text);
    check(messages.some((m) => m.includes("check 3: requirements.txt is missing")), "problem not shown");
    check((await runs()).length === before, "a run was started");
  });

  await step("training in a terminal raises the alarm", async () => {
    const terminal = vscode.window.createTerminal({ name: "outside", cwd: project, shellPath: "powershell.exe" });
    terminal.show();
    await until("shell integration", async () => terminal.shellIntegration, 60);
    terminal.shellIntegration.executeCommand("torchrun --help");
    const file = path.join(project, ".vft", "alarms.jsonl");
    await until("the flag file", async () => fs.existsSync(file) && fs.readFileSync(file, "utf8").includes("outside_train_action"), 30);
    terminal.dispose();
  });

  await step("Train offers to clear outputs/, and Cancel closes the run and stops every process", async () => {
    const config = path.join(project, "configs", "train.yaml");
    fs.writeFileSync(config, fs.readFileSync(config, "utf8").replace("steps: 60", "steps: 100000"));
    fs.mkdirSync(path.join(project, "outputs"), { recursive: true });
    fs.writeFileSync(path.join(project, "outputs", "old.json"), "{}");
    const run = await trainAndWaitForRun();
    check(answers.askedToClear, "did not ask before clearing outputs/");
    await until("training", async () => ["seed_made", "log_piece"].includes(await stateOf(run.run_id)), 150);
    await sleep(8000);
    await vscode.commands.executeCommand("verifiedFt.cancel");
    await until("closed", async () => (await stateOf(run.run_id)) === "closed", 30);
    await until("every training process to be gone", async () => alive() === 0, 20);
    const t = await api(`/runs/${run.run_id}/trace`);
    check(t.summary.flags.includes("outside_train_action"), "the terminal flag is not on the record: " + JSON.stringify(t.summary.flags));
  });

  await step("Create project from template fills an empty folder", async () => {
    answers.folder = fs.mkdtempSync(path.join(os.tmpdir(), "vft-new-"));
    await vscode.commands.executeCommand("verifiedFt.newProject");
    check(fs.existsSync(path.join(answers.folder, "vft.json")) && fs.existsSync(path.join(answers.folder, "src", "train.py")), "files missing");
    fs.rmSync(answers.folder, { recursive: true, force: true });
    answers.folder = undefined;
  });

  await step("My runs lists the runs", async () => {
    await vscode.commands.executeCommand("verifiedFt.runs");
    check(answers.runList && answers.runList.length >= 2, "list: " + JSON.stringify(answers.runList));
  });

  await step("a wrong token shows a clear message", async () => {
    answers.token = "not-a-real-token";
    await vscode.commands.executeCommand("verifiedFt.setup");
    fs.rmSync(path.join(project, "outputs"), { recursive: true, force: true });
    messages.length = 0;
    await vscode.commands.executeCommand("verifiedFt.train");
    await until("the message", async () => messages.some((m) => m.includes("did not accept your token")), 90);
  });

  const failed = results.filter((r) => !r.ok);
  if (failed.length) throw new Error(failed.length + " step(s) failed");
};
