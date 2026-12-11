// The rules of use (PLAN section 2). Shown before the first Train; the user has to agree once.
import * as vscode from "vscode";

export const RULES = [
  "Follow the project structure (STRUCTURE.md). It is checked before Train and again on the server.",
  "Train only with the Train action. Training started in a terminal is not recorded and cannot be submitted.",
  "One run at a time on one PC.",
  "Keep code and data inside the project folder. The base model comes from Hugging Face with a fixed commit.",
  "No secrets in the folder (.env, keys, tokens). They are skipped. A run that needs them fails.",
  "Your training code must read the seed from VFT_SEED, write only inside outputs/, and use no network.",
  "Any stop closes the run for good: cancel, crash, sleep, power cut, lost network, VS Code closed. No resume.",
  "Keep the PC awake and online during a run.",
  "Do not edit project files during a run. Edits do not change the run, but they are flagged on the record.",
  "Use the same software as the server (OS, PyTorch, CUDA, GPU, libraries). A different PC cannot start.",
  "One GPU. No notebooks, no multi-GPU.",
  "After a run finishes: Submit or Delete within 7 days.",
  "The operator of the server can read your files, because the replay needs them.",
];

const KEY = "verifiedFt.rulesAccepted.v1";
const text = RULES.map((r, i) => `${i + 1}. ${r}`).join("\n\n");

export async function agreed(context: vscode.ExtensionContext): Promise<boolean> {
  if (context.globalState.get(KEY)) return true;
  const pick = await vscode.window.showInformationMessage("Rules of use", { modal: true, detail: text }, "I agree");
  if (pick !== "I agree") return false;
  await context.globalState.update(KEY, true);
  return true;
}

export function showRules() {
  vscode.window.showInformationMessage("Rules of use", { modal: true, detail: text });
}
