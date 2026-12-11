// The Train action (and Cancel). The checks and the run itself live in the Python client, the same code the
// server uses; this file asks the user and starts it.
import * as cp from "child_process";
import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";
import { Api, parseReport, parseRunId, problemLines, Report } from "./lib";
import { openTrace, Panel } from "./panel";
import { agreed } from "./rules";

export const cfg = () => vscode.workspace.getConfiguration("verifiedFt");

interface Active { api: Api; child?: cp.ChildProcess; runId?: string; problem?: string; }

/** The verified-ft folder; asked for once if the setting is empty. */
export async function clientFolder(): Promise<string | undefined> {
  const set = cfg().get<string>("clientPath");
  if (set && fs.existsSync(path.join(set, "client", "cli.py"))) return set;
  const picked = (await vscode.window.showOpenDialog({ canSelectFolders: true, canSelectFiles: false, title: "Where is the verified-ft folder? (it holds client/)" }))?.[0].fsPath;
  if (!picked) return undefined;
  if (!fs.existsSync(path.join(picked, "client", "cli.py"))) throw new Error("That folder has no client/cli.py.");
  await cfg().update("clientPath", picked, vscode.ConfigurationTarget.Global);
  return picked;
}

/** The workspace folder that holds vft.json. */
async function projectFolder(): Promise<string | undefined> {
  const folders = vscode.workspace.workspaceFolders ?? [];
  const found = folders.filter((f) => fs.existsSync(path.join(f.uri.fsPath, "vft.json")));
  if (found.length === 1) return found[0].uri.fsPath;
  if (found.length > 1) {
    return (await vscode.window.showQuickPick(found.map((f) => f.uri.fsPath), { title: "Which project?" }));
  }
  const pick = await vscode.window.showWarningMessage("No vft.json in this folder. Open a project folder, or create one from the template.", "Create project from template");
  if (pick) vscode.commands.executeCommand("verifiedFt.newProject");
  return undefined;
}

export class Trainer {
  private active: Active | undefined;
  private starting = false;
  private timer: NodeJS.Timeout | undefined;

  constructor(private readonly context: vscode.ExtensionContext, private readonly panel: Panel, private readonly api: () => Promise<Api>) {}

  async train() {
    if (this.active || this.starting) { vscode.window.showWarningMessage("Training is already running. Cancel it to start over."); return; }
    this.starting = true;
    try { await this.prepareAndStart(); } finally { this.starting = false; }
  }

  private async prepareAndStart() {
    if (!vscode.workspace.isTrusted) { vscode.window.showWarningMessage("Train runs this folder's code. Trust the folder first (Workspaces: Manage Workspace Trust)."); return; }
    if (!(await agreed(this.context))) return;
    const project = await projectFolder();
    if (!project) return;
    const api = await this.api();
    const client = await clientFolder();
    if (!client) return;
    await vscode.workspace.saveAll(false);

    let report = await this.check(client, project);
    if (report.outputs.length && report.problems.every((p) => p.check === 5)) {           // offer to clear, never without asking
      const ok = await vscode.window.showWarningMessage("outputs/ is not empty.", { modal: true, detail: `Train needs an empty outputs/ folder. Delete these ${report.outputs.length} files?\n\n${report.outputs.slice(0, 15).join("\n")}` }, "Delete them");
      if (ok !== "Delete them") return;
      fs.rmSync(path.join(project, "outputs"), { recursive: true, force: true });
      report = await this.check(client, project);
    }
    if (report.problems.length) {
      this.panel.clearLog();
      this.panel.log("Training was not started. The project does not follow the required structure:");
      for (const line of problemLines(report.problems)) this.panel.log("  " + line);
      vscode.window.showErrorMessage("Training was not started: the project does not follow the structure.", { modal: true, detail: problemLines(report.problems).join("\n") });
      return;
    }
    const skipped = report.skipped.map(([p, why]) => `  ${p} (${why})`).join("\n") || "  none";
    const detail = `${report.files.length} files of ${project} will be locked and sent.\n\nNot sent:\n${skipped}\n\nTraining cannot be paused, edited or resumed. Cancelling closes the run for good.`;
    if ((await vscode.window.showWarningMessage("Train this project?", { modal: true, detail }, "Train")) !== "Train") return;
    this.start(client, project, api);
  }

  private args(project: string, extra: string[]) {
    const args = ["-m", "client.cli", "--project", project, ...extra];
    if (cfg().get<string>("modelStore")) args.push("--models", cfg().get<string>("modelStore")!);
    if (cfg().get<string>("device")) args.push("--device", cfg().get<string>("device")!);
    return args;
  }

  private spawn(client: string, args: string[], env: NodeJS.ProcessEnv = {}) {
    return cp.spawn(cfg().get<string>("pythonPath") || "python", args,
      { cwd: client, env: { ...process.env, PYTHONUNBUFFERED: "1", PYTHONIOENCODING: "utf-8", ...env } });
  }

  private check(client: string, project: string): Promise<Report> {
    return new Promise((resolve, reject) => {
      const child = this.spawn(client, this.args(project, ["--list-only"]));
      let out = "", err = "";
      child.stdout!.on("data", (d) => (out += d));
      child.stderr!.on("data", (d) => (err += d));
      child.on("error", (e) => reject(new Error("Could not start Python: " + e.message)));
      child.on("close", () => {
        try { resolve(parseReport(out)); }
        catch { this.panel.log(err); reject(new Error("The structure check did not run. See the Verified FT output.")); }
      });
    });
  }

  private start(client: string, project: string, api: Api) {
    const run: Active = { api };
    this.active = run;
    this.panel.clearLog();
    this.panel.setState("starting…", true);
    // the token goes in the environment, not on the command line, where other programs could see it
    const child = this.spawn(client, this.args(project, ["--server", api.server, "--yes"]), { VFT_TOKEN: api.token, VFT_SERVER_CERT: api.certificate });
    run.child = child;
    let buffer = "";
    const feed = (d: Buffer) => {
      buffer += d.toString("utf8");
      let i: number;
      while ((i = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, i).replace(/\r$/, "");
        buffer = buffer.slice(i + 1);
        this.panel.log(line);
        if (/^(Could not start:|Another verified run)/.test(line)) run.problem = line;
        const id = parseRunId(line);
        if (id) { run.runId = id; this.poll(); }
      }
    };
    child.stdout!.on("data", feed);
    child.stderr!.on("data", feed);
    child.on("error", (e) => { run.problem = "Could not start Python: " + e.message; this.done(run); });
    child.on("close", () => this.done(run));
  }

  private poll() {
    clearInterval(this.timer);
    this.timer = setInterval(async () => {
      const run = this.active;
      if (!run?.runId) return;
      try {
        const r = (await run.api.runs()).find((x) => x.run_id === run.runId);
        if (r && this.active === run) this.panel.setState(`run ${run.runId.slice(0, 8)}: ${r.state}`, true);
      } catch { /* server busy */ }
    }, 3000);
  }

  private async done(run: Active) {
    if (this.active !== run) return;
    clearInterval(this.timer);
    this.active = undefined;
    if (!run.runId) {
      this.panel.setState("no run started", false);
      vscode.window.showWarningMessage(run.problem || "Nothing was started (see the Verified FT output).");
      return;
    }
    let state = "unknown";
    try { state = (await run.api.runs()).find((x) => x.run_id === run.runId)?.state ?? state; } catch { /* ignore */ }
    this.panel.setState(`run ${run.runId.slice(0, 8)}: ${state}`, false);
    const message = state === "finished" ? "Training finished and uploaded. Open the trace to Submit or Delete."
      : `The run ended in state "${state}".` + (state === "closed" ? " It cannot be resumed: start again from the beginning." : "");
    if (await vscode.window.showInformationMessage(message, "Open trace")) openTrace(run.api, run.runId);
  }

  async cancel() {
    const run = this.active;
    if (!run) { vscode.window.showInformationMessage("Nothing is training."); return; }
    const ok = await vscode.window.showWarningMessage("Cancel training?", { modal: true, detail: "The run is closed for good on the record. You must start again from the beginning." }, "Cancel training");
    if (ok !== "Cancel training") return;
    if (run.runId) { try { await run.api.cancel(run.runId, "cancelled by the user (VS Code)"); } catch { /* the server's timer closes it */ } }
    killTree(run.child);
  }

  /** Closing VS Code ends the run (rule 7). */
  async shutdown() {
    const run = this.active;
    if (!run) return;
    killTree(run.child);
    if (run.runId) { try { await run.api.cancel(run.runId, "VS Code was closed"); } catch { /* the 120 s timer closes it */ } }
  }
}

// Stop the client AND the training it started. On Windows child.kill() ends only the first process.
function killTree(child: cp.ChildProcess | undefined) {
  if (!child?.pid) return;
  try {
    if (process.platform === "win32") cp.spawnSync("taskkill", ["/pid", String(child.pid), "/T", "/F"], { windowsHide: true });
    else child.kill();
  } catch { /* already gone */ }
}
