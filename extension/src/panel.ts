// What the user sees: the status bar, the side panel, the output channel and the trace page.
import * as vscode from "vscode";
import { Api, traceHtml } from "./lib";

const PANEL_HTML = `<!DOCTYPE html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<style>body{font-family:var(--vscode-font-family);padding:8px}button{width:100%;margin:4px 0;padding:6px;border:0;color:var(--vscode-button-foreground);background:var(--vscode-button-background);cursor:pointer}
button.stop{background:var(--vscode-errorForeground)}button.alt{background:var(--vscode-button-secondaryBackground);color:var(--vscode-button-secondaryForeground)}button:disabled{opacity:.4;cursor:default}
#st{margin:6px 0 10px;font-weight:600}pre{white-space:pre-wrap;font-size:11px;max-height:50vh;overflow:auto;background:var(--vscode-textCodeBlock-background);padding:6px}small{opacity:.8}</style></head><body>
<div id="st">idle</div>
<button id="train" data-a="train">&#9654; Train</button>
<button id="cancel" class="stop" data-a="cancel" disabled>&#9632; Cancel (ends the run for good)</button>
<button class="alt" data-a="newProject">Create project from template</button>
<button class="alt" data-a="setup">Set server and token</button>
<button class="alt" data-a="runs">My runs and trace</button>
<button class="alt" data-a="rules">Rules of use</button>
<small>Train locks your project, records the run and trains. It cannot be paused or resumed.</small>
<pre id="log"></pre>
<script>const vs = acquireVsCodeApi();
document.addEventListener("click", (e) => { const a = e.target && e.target.dataset && e.target.dataset.a; if (a) vs.postMessage({ action: a }); });
window.addEventListener("message", (e) => { const m = e.data;
  if (m.state !== undefined) { document.getElementById("st").textContent = m.state; document.getElementById("train").disabled = m.active; document.getElementById("cancel").disabled = !m.active; }
  if (m.log) { const l = document.getElementById("log"); l.textContent = m.log.join(String.fromCharCode(10)); l.scrollTop = l.scrollHeight; } });
vs.postMessage({ action: "ready" });</script></body></html>`;

const ACTIONS = ["train", "cancel", "newProject", "setup", "runs", "rules"];

export class Panel implements vscode.WebviewViewProvider, vscode.Disposable {
  private view: vscode.WebviewView | undefined;
  private lines: string[] = [];
  private state = "idle";
  private busy = false;
  private readonly output = vscode.window.createOutputChannel("Verified FT");
  private readonly status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 10);
  private readonly trainItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 9);
  private readonly cancelItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 9);

  constructor() {
    this.status.command = "verifiedFt.runs";
    this.trainItem.text = "$(play) Train";
    this.trainItem.tooltip = "Lock the project, record the run and train";
    this.trainItem.command = "verifiedFt.train";
    this.cancelItem.text = "$(debug-stop) Cancel";
    this.cancelItem.tooltip = "Cancel: closes the run for good";
    this.cancelItem.command = "verifiedFt.cancel";
    this.cancelItem.backgroundColor = new vscode.ThemeColor("statusBarItem.errorBackground");
    this.setState("idle", false);
  }

  setState(state: string, busy: boolean) {
    this.state = state;
    this.busy = busy;
    this.status.text = (busy ? "$(sync~spin) " : "$(verified) ") + state;
    this.status.show();
    if (busy) { this.trainItem.hide(); this.cancelItem.show(); } else { this.trainItem.show(); this.cancelItem.hide(); }
    this.view?.webview.postMessage({ state, active: busy, log: this.lines.slice(-60) });
  }

  log(line: string) {
    this.output.appendLine(line);
    this.lines.push(line);
    if (this.lines.length > 400) this.lines.splice(0, 200);
    this.view?.webview.postMessage({ log: this.lines.slice(-60) });
  }

  clearLog() { this.lines = []; this.output.clear(); this.output.show(true); }

  resolveWebviewView(view: vscode.WebviewView) {
    this.view = view;
    view.webview.options = { enableScripts: true };
    view.webview.html = PANEL_HTML;
    view.webview.onDidReceiveMessage((m) => {
      if (m.action === "ready") this.setState(this.state, this.busy);
      else if (ACTIONS.includes(m.action)) vscode.commands.executeCommand("verifiedFt." + m.action);
    });
    view.onDidDispose(() => { this.view = undefined; });
  }

  dispose() { this.output.dispose(); this.status.dispose(); this.trainItem.dispose(); this.cancelItem.dispose(); }
}

export function openTrace(api: Api, runId: string) {
  const panel = vscode.window.createWebviewPanel("verifiedFtTrace", `Run ${runId.slice(0, 8)}`, vscode.ViewColumn.Beside, { enableScripts: true });
  const render = async () => {
    try { panel.webview.html = traceHtml(await api.trace(runId)); }
    catch (e) { panel.webview.html = `<body><p>${String((e as Error).message).replace(/</g, "&lt;")}</p></body>`; }
  };
  panel.webview.onDidReceiveMessage(async (m) => {
    try {
      if (m.action === "submit") await api.submit(runId);
      if (m.action === "delete") {
        const ok = await vscode.window.showWarningMessage("Delete this run's files?", { modal: true, detail: "The server removes the files. The record keeps a 'deleted' entry." }, "Delete");
        if (ok !== "Delete") return;
        await api.remove(runId);
      }
    } catch (e) { vscode.window.showErrorMessage((e as Error).message); }
    render();
  });
  render();
  const timer = setInterval(() => { if (panel.visible) render(); }, 8000);
  panel.onDidDispose(() => clearInterval(timer));
}
