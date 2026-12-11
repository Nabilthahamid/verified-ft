"use strict";
const vscode = require("vscode");
const cp = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { PRESETS, buildSpec, parseRunId, Api, traceHtml } = require("./lib");

let output, statusItem, startItem, stopItem, active = null, panelView = null, stateText = "idle", logLines = [];       // active = { child, runId, api }
let secrets;

const cfg = () => vscode.workspace.getConfiguration("verifiedFt");

async function api() {
  const token = await secrets.get("verifiedFt.token");
  if (!token) throw new Error('No token yet. Run "Verified FT: Set server and token".');
  return new Api(cfg().get("server"), token);
}

function setStatus(text, busy) {
  stateText = text;
  statusItem.text = (busy ? "$(sync~spin) " : "$(verified) ") + text;
  statusItem.show();
  refreshUi();
}

// Start is offered only when no run is active, Stop only while one is. Neither pauses anything.
function refreshUi() {
  if (startItem) { if (active) startItem.hide(); else startItem.show(); }
  if (stopItem) { if (active) stopItem.show(); else stopItem.hide(); }
  if (panelView) panelView.webview.postMessage({ type: "state", state: stateText, active: !!active, log: logLines.slice(-60) });
}

function addLog(line) { output.appendLine(line); logLines.push(line); if (logLines.length > 400) logLines.splice(0, 200); if (panelView) panelView.webview.postMessage({ type: "log", log: logLines.slice(-60) }); }

const PANEL_HTML = `<!DOCTYPE html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<style>body{font-family:var(--vscode-font-family);padding:8px}button{width:100%;margin:4px 0;padding:6px;border:0;color:var(--vscode-button-foreground);background:var(--vscode-button-background);cursor:pointer}
button.stop{background:var(--vscode-errorForeground)}button.alt{background:var(--vscode-button-secondaryBackground);color:var(--vscode-button-secondaryForeground)}button:disabled{opacity:.4;cursor:default}
#st{margin:6px 0 10px;font-weight:600}pre{white-space:pre-wrap;font-size:11px;max-height:50vh;overflow:auto;background:var(--vscode-textCodeBlock-background);padding:6px}small{opacity:.8}</style></head><body>
<div id="st">idle</div>
<button id="start" data-a="start">&#9654; Start a verified run</button>
<button id="stop" class="stop" data-a="cancel" disabled>&#9632; Stop (ends the run for good)</button>
<button class="alt" data-a="setup">Set server and token</button>
<button class="alt" data-a="runs">My runs and trace</button>
<small>Once started, a run cannot be paused or resumed. Stopping closes it; you start again from the beginning.</small>
<pre id="log"></pre>
<script>const vs = acquireVsCodeApi();
document.addEventListener("click", (e) => { const a = e.target && e.target.dataset && e.target.dataset.a; if (a) vs.postMessage({ action: a }); });
window.addEventListener("message", (e) => { const m = e.data;
  if (m.state !== undefined) { document.getElementById("st").textContent = m.state; document.getElementById("start").disabled = m.active; document.getElementById("stop").disabled = !m.active; }
  if (m.log) { const l = document.getElementById("log"); l.textContent = m.log.join(String.fromCharCode(10)); l.scrollTop = l.scrollHeight; } });
vs.postMessage({ action: "ready" });</script></body></html>`;

async function setup() {
  const server = await vscode.window.showInputBox({ prompt: "Server address", value: cfg().get("server"), ignoreFocusOut: true });
  if (!server) return;
  const token = await vscode.window.showInputBox({ prompt: "Your access token (kept in VS Code's secret storage)", password: true, ignoreFocusOut: true });
  if (!token) return;
  await cfg().update("server", server, vscode.ConfigurationTarget.Global);
  await secrets.store("verifiedFt.token", token);
  vscode.window.showInformationMessage("Verified FT: server and token saved.");
}

function pythonArgs(extra) {
  const client = cfg().get("clientPath");
  if (!client || !fs.existsSync(path.join(client, "client", "cli.py"))) throw new Error('Set "verifiedFt.clientPath" to the verified-ft folder (it holds client/cli.py).');
  return { py: cfg().get("pythonPath") || "python", cwd: client, args: ["-m", "client.cli", ...extra] };
}

function runPython(extra, onLine) {
  const { py, cwd, args } = pythonArgs(extra);
  const child = cp.spawn(py, args, { cwd, env: { ...process.env, PYTHONUNBUFFERED: "1", PYTHONIOENCODING: "utf-8" } });
  let buf = "";
  const feed = (d) => { buf += d.toString("utf8"); let i; while ((i = buf.indexOf("\n")) >= 0) { onLine(buf.slice(0, i).replace(/\r$/, "")); buf = buf.slice(i + 1); } };
  child.stdout.on("data", feed); child.stderr.on("data", feed);
  return child;
}

// Stop the client AND the trainer it started. On Windows child.kill() ends only the first process; the others keep training.
function killTree(child) {
  if (!child || !child.pid) return;
  try {
    if (process.platform === "win32") cp.spawnSync("taskkill", ["/pid", String(child.pid), "/T", "/F"], { windowsHide: true });
    else child.kill();
  } catch { /* already gone */ }
}

function listFiles(codeDir) {
  return new Promise((resolve, reject) => {
    let out = "";
    const { py, cwd, args } = pythonArgs(["--list-only", "--code-dir", codeDir]);
    const c = cp.spawn(py, args, { cwd });
    c.stdout.on("data", (d) => (out += d)); c.stderr.on("data", (d) => output.append(d.toString()));
    c.on("error", reject);
    c.on("close", (code) => { try { resolve(JSON.parse(out.trim().split("\n").pop())); } catch { reject(new Error("could not list the codebase files (exit " + code + ")")); } });
  });
}

async function pickFilter() {
  const picks = await vscode.window.showQuickPick(PRESETS, { canPickMany: true, title: "Data filters (all must pass; none = keep every row)", placeHolder: "Pick filters, or press Enter for none; or Escape to pick your own JSON file", ignoreFocusOut: true });
  if (picks === undefined) {
    const f = await vscode.window.showOpenDialog({ canSelectMany: false, filters: { "Filter spec": ["json"] }, title: "Filter spec (.json)" });
    return f && f[0].fsPath;
  }
  const filters = [];
  for (const p of picks) {
    let v;
    if (p.ask) { v = await vscode.window.showInputBox({ prompt: p.ask, ignoreFocusOut: true }); if (v === undefined) return undefined; }
    filters.push(...p.build(v));
  }
  const file = path.join(fs.mkdtempSync(path.join(os.tmpdir(), "vft-")), "filter.json");
  fs.writeFileSync(file, buildSpec(filters));
  return file;
}

async function start() {
  if (active) { vscode.window.showWarningMessage("A verified run is already active. It cannot be paused; cancel it to start over."); return; }
  const a = await api();
  const dataset = (await vscode.window.showOpenDialog({ canSelectMany: false, filters: { Dataset: ["jsonl"] }, title: "Dataset (.jsonl)" }) || [])[0];
  if (!dataset) return;
  const wsFolder = vscode.workspace.workspaceFolders && vscode.workspace.workspaceFolders[0].uri.fsPath;
  const codeDir = wsFolder || ((await vscode.window.showOpenDialog({ canSelectFolders: true, canSelectFiles: false, title: "Codebase folder" }) || [])[0] || {}).fsPath;
  if (!codeDir) return;
  let modelDir = cfg().get("modelDir");
  if (!modelDir) { modelDir = ((await vscode.window.showOpenDialog({ canSelectFolders: true, canSelectFiles: false, title: "Base model folder" }) || [])[0] || {}).fsPath; if (!modelDir) return; }
  const filterFile = await pickFilter();
  if (!filterFile) return;
  const settingsText = await vscode.window.showInputBox({ prompt: 'Trainer settings as JSON (optional), for example {"steps": 200, "lr": 0.0002}', value: "{}", ignoreFocusOut: true });
  if (settingsText === undefined) return;
  try { JSON.parse(settingsText); } catch { vscode.window.showErrorMessage("Settings are not valid JSON."); return; }

  const { files, skipped } = await listFiles(codeDir);
  const detail = `${files.length} files of ${codeDir} will be sent and locked.\n\nSkipped (secrets, weights, large files, links):\n${skipped.map(([p, why]) => `  ${p} (${why})`).join("\n") || "  none"}\n\nAfter you press Start the run cannot be paused, edited or resumed. Stopping it closes it for good.`;
  const ok = await vscode.window.showWarningMessage("Start a verified run?", { modal: true, detail }, "Start");
  if (ok !== "Start") return;

  output.clear(); logLines = []; output.show(true);
  const extra = ["--server", a.server, "--token", a.token, "--dataset", dataset.fsPath, "--code-dir", codeDir, "--filter-file", filterFile, "--model-dir", modelDir, "--settings", settingsText, "--yes"];
  if (cfg().get("device")) extra.push("--device", cfg().get("device"));
  setStatus("starting…", true);
  active = { runId: null, api: a, child: null, cancelling: false };
  refreshUi();
  const child = runPython(extra, (line) => {
    addLog(line);
    if (line.startsWith("Could not start:") || line.startsWith("Another verified run")) active.problem = line;
    const id = parseRunId(line); if (id) { active.runId = id; poll(); }
  });
  active.child = child;
  child.on("error", (e) => { vscode.window.showErrorMessage("Could not start Python: " + e.message); finish(null); });
  child.on("close", (code) => finish(code));
}

let timer;
function poll() {
  clearInterval(timer);
  timer = setInterval(async () => {
    if (!active || !active.runId) return;
    try { const r = (await active.api.runs()).find((x) => x.run_id === active.runId); if (r) setStatus(`run ${active.runId.slice(0, 8)}: ${r.state}`, true); } catch { /* server busy */ }
  }, 3000);
}

async function finish(code) {
  clearInterval(timer);
  const run = active; active = null;
  if (!run) return;
  if (run.runId) {
    let state = "?";
    try { state = (await run.api.runs()).find((x) => x.run_id === run.runId).state; } catch { /* ignore */ }
    setStatus(`run ${run.runId.slice(0, 8)}: ${state}`, false);
    const pick = await vscode.window.showInformationMessage(state === "finished" ? "Training finished and uploaded. Open the trace to Submit or Delete." : `The run ended in state "${state}".` + (state === "closed" ? " It cannot be resumed: start again from the beginning." : ""), "Open trace");
    if (pick) openTrace(run.api, run.runId);
  } else { setStatus("no run started", false); vscode.window.showWarningMessage(run.problem || "Nothing was started (see the Verified FT output)."); }
}

async function cancel() {
  if (!active) { vscode.window.showInformationMessage("No active run."); return; }
  const ok = await vscode.window.showWarningMessage("Cancel the run?", { modal: true, detail: "The run is closed for good on the record. You must start again from the beginning." }, "Cancel the run");
  if (ok !== "Cancel the run") return;
  const run = active;
  if (run.runId) { try { await run.api.cancel(run.runId, "cancelled by the user (VS Code)"); } catch { /* the server's timer closes it */ } }
  killTree(run.child);
}

function openTrace(a, runId) {
  const panel = vscode.window.createWebviewPanel("verifiedFtTrace", `Run ${runId.slice(0, 8)}`, vscode.ViewColumn.Beside, { enableScripts: true });
  const render = async () => { try { panel.webview.html = traceHtml(await a.trace(runId)); } catch (e) { panel.webview.html = `<body><p>${e.message}</p></body>`; } };
  panel.webview.onDidReceiveMessage(async (m) => {
    try {
      if (m.action === "submit") await a.submit(runId);
      if (m.action === "delete") { const ok = await vscode.window.showWarningMessage("Delete this run's files?", { modal: true, detail: "The server removes the files. The record keeps a 'deleted' entry." }, "Delete"); if (ok !== "Delete") return; await a.remove(runId); }
    } catch (e) { vscode.window.showErrorMessage(e.message); }
    render();
  });
  render();
  const t = setInterval(() => { if (panel.visible) render(); }, 8000);
  panel.onDidDispose(() => clearInterval(t));
}

async function runs() {
  const a = await api();
  const list = await a.runs();
  if (!list.length) { vscode.window.showInformationMessage("No runs yet."); return; }
  const pick = await vscode.window.showQuickPick(list.map((r) => ({ label: r.run_id.slice(0, 8), description: r.state, detail: `${r.entries} entries · ${r.run_id}`, id: r.run_id })), { title: "My runs" });
  if (pick) openTrace(a, pick.id);
}

function guard(fn) { return async () => { try { await fn(); } catch (e) { vscode.window.showErrorMessage("Verified FT: " + e.message); } }; }

function activate(context) {
  secrets = context.secrets;
  output = vscode.window.createOutputChannel("Verified FT");
  statusItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 10);
  statusItem.command = "verifiedFt.runs";
  startItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 9); startItem.text = "$(play) Start"; startItem.tooltip = "Start a verified run"; startItem.command = "verifiedFt.start";
  stopItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 9); stopItem.text = "$(debug-stop) Stop"; stopItem.tooltip = "Stop: closes the run for good, start again from the beginning"; stopItem.command = "verifiedFt.cancel";
  stopItem.backgroundColor = new vscode.ThemeColor("statusBarItem.errorBackground");
  setStatus("idle", false);
  const provider = { resolveWebviewView(view) {
    panelView = view; view.webview.options = { enableScripts: true }; view.webview.html = PANEL_HTML;
    view.webview.onDidReceiveMessage((m) => { if (m.action === "ready") refreshUi(); else if (["start", "cancel", "setup", "runs"].includes(m.action)) vscode.commands.executeCommand("verifiedFt." + m.action); });
    view.onDidDispose(() => { panelView = null; });
  } };
  context.subscriptions.push(output, statusItem, startItem, stopItem,
    vscode.window.registerWebviewViewProvider("verifiedFt.panel", provider),
    vscode.commands.registerCommand("verifiedFt.setup", guard(setup)),
    vscode.commands.registerCommand("verifiedFt.start", guard(start)),
    vscode.commands.registerCommand("verifiedFt.cancel", guard(cancel)),
    vscode.commands.registerCommand("verifiedFt.runs", guard(runs)));
}

// Closing VS Code ends the run: the Python client is stopped and the server closes the run (at once if the cancel gets through, otherwise after 120 s).
async function deactivate() {
  if (!active) return;
  killTree(active.child);
  if (active.runId) { try { await active.api.cancel(active.runId, "VS Code was closed"); } catch { /* the 120 s timer closes it */ } }
}

module.exports = { activate, deactivate };
