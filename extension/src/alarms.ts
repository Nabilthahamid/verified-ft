// The one alarm only VS Code can see: training started in a terminal, outside the Train action.
// It is written into .vft/alarms.jsonl; the client adds it to the record of the current or next run.
import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";
import { looksLikeTraining } from "./detect";

export function watchTerminals(say: (line: string) => void): vscode.Disposable {
  return vscode.window.onDidStartTerminalShellExecution((event) => {
    const command = event.execution.commandLine.value;
    const cwd = event.execution.cwd?.fsPath;
    for (const folder of vscode.workspace.workspaceFolders ?? []) {
      const root = folder.uri.fsPath;
      if (!fs.existsSync(path.join(root, "vft.json"))) continue;
      if (!looksLikeTraining(command, (script) => {
        try { return fs.readFileSync(path.resolve(cwd ?? root, script), "utf8"); } catch { return null; }
      })) continue;
      record(root, command);
      say("Flag: a training command ran in a terminal. It is not recorded and cannot be submitted.");
      vscode.window.showWarningMessage("Training in a terminal is not recorded and cannot be submitted. Use Verified FT: Train. A flag is added to your next record.");
    }
  });
}

function record(root: string, command: string) {
  try {
    fs.mkdirSync(path.join(root, ".vft"), { recursive: true });
    // only the program name is kept: a command line can hold passwords
    const detail = command.trim().split(/\s+/)[0].slice(0, 100);
    fs.appendFileSync(path.join(root, ".vft", "alarms.jsonl"), JSON.stringify({ flag: "outside_train_action", detail }) + "\n");
  } catch { /* a read-only folder: the warning is still shown */ }
}
