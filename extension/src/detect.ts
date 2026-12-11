// Does a terminal command look like training? A hint for the alarm, not proof (PLAN section 4).

const LAUNCHERS = /(^|[\\/\s"'&;|])(accelerate(\.exe)?["']?\s+launch|torchrun(\.exe)?|deepspeed(\.exe)?)(?=["'\s]|$)/i;
const PYTHON_SCRIPT = /(^|[\\/\s"'&;|])(python[\d.]*|py)(\.exe)?["']?\s+(?:-[A-Za-z]\s+)*["']?([^\s"']+\.py)/i;
const imports = (code: string, name: string) => new RegExp(`^\\s*(import|from)\\s+${name}\\b`, "m").test(code);

/** readScript(path as typed in the command) returns the file's text, or null if it cannot be read. */
export function looksLikeTraining(command: string, readScript: (path: string) => string | null): boolean {
  if (LAUNCHERS.test(command)) return true;
  const m = PYTHON_SCRIPT.exec(command);
  const code = m ? readScript(m[4]) : null;
  return code !== null && imports(code, "torch") && imports(code, "transformers");
}
