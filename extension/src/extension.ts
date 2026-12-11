// Entry point: connect the commands to the Train action, the panel and the alarms.
import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";
import { watchTerminals } from "./alarms";
import { Api, checkAddress, fetchTrusting } from "./lib";
import { openTrace, Panel } from "./panel";
import { showRules } from "./rules";
import { cfg, clientFolder, Trainer } from "./train";

let trainer: Trainer | undefined;

export function activate(context: vscode.ExtensionContext) {
  const panel = new Panel();
  const api = async () => {
    const token = await context.secrets.get("verifiedFt.token");
    if (!token) throw new Error('No token yet. Run "Verified FT: Set server and token".');
    const server = cfg().get<string>("server")!;
    const cert = server.startsWith("https:") ? cfg().get<string>("serverCert") || "" : "";
    if (cert && !fs.existsSync(cert)) throw new Error(`The certificate file ${cert} is missing. Run "Verified FT: Set server and token".`);
    return new Api(server, token, cert ? fetchTrusting(fs.readFileSync(cert)) : fetch, cert);
  };
  const t = (trainer = new Trainer(context, panel, api));

  async function setup() {
    const server = await vscode.window.showInputBox({ prompt: "Server address", value: cfg().get<string>("server"), ignoreFocusOut: true });
    if (!server) return;
    checkAddress(server);
    let cert = "";
    if (server.startsWith("https:")) {
      const picked = await vscode.window.showOpenDialog({ canSelectFiles: true, canSelectFolders: false, title: "Pick the certificate file the server's owner sent you (server.crt)", openLabel: "Use this certificate", filters: { Certificate: ["crt", "pem"] } });
      if (!picked) return;
      cert = picked[0].fsPath;
    }
    const token = await vscode.window.showInputBox({ prompt: "Your access token (kept in VS Code's secret storage)", password: true, ignoreFocusOut: true });
    if (!token) return;
    await cfg().update("server", server, vscode.ConfigurationTarget.Global);
    await cfg().update("serverCert", cert, vscode.ConfigurationTarget.Global);
    await context.secrets.store("verifiedFt.token", token);
    vscode.window.showInformationMessage("Verified FT: server and token saved.");
  }

  async function newProject() {
    const client = await clientFolder();
    if (!client) return;
    const dest = (await vscode.window.showOpenDialog({ canSelectFolders: true, canSelectFiles: false, title: "Pick an EMPTY folder for the new project", openLabel: "Create here" }))?.[0];
    if (!dest) return;
    if (fs.readdirSync(dest.fsPath).length) throw new Error("That folder is not empty. Pick or make an empty one.");
    fs.cpSync(path.join(client, "templates", "vft-project-template"), dest.fsPath, { recursive: true });
    const open = await vscode.window.showInformationMessage("Project created from the template.", "Open it");
    if (open) vscode.commands.executeCommand("vscode.openFolder", dest);
  }

  async function runs() {
    const a = await api();
    const list = await a.runs();
    if (!list.length) { vscode.window.showInformationMessage("No runs yet."); return; }
    const pick = await vscode.window.showQuickPick(list.map((r) => ({ label: r.run_id.slice(0, 8), description: r.state, detail: `${r.entries} entries · ${r.run_id}`, id: r.run_id })), { title: "My runs" });
    if (pick) openTrace(a, pick.id);
  }

  const command = (name: string, fn: () => unknown) => vscode.commands.registerCommand("verifiedFt." + name, async () => {
    try { await fn(); } catch (e) { vscode.window.showErrorMessage("Verified FT: " + (e as Error).message); }
  });

  context.subscriptions.push(panel,
    vscode.window.registerWebviewViewProvider("verifiedFt.panel", panel),
    watchTerminals((line) => panel.log(line)),
    command("train", () => t.train()),
    command("cancel", () => t.cancel()),
    command("newProject", newProject),
    command("setup", setup),
    command("runs", runs),
    command("rules", showRules));
}

export function deactivate() {
  return trainer?.shutdown();
}
