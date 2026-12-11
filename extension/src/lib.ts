// Logic with no VS Code in it, so it can be tested with plain Node.
import * as https from "https";

export interface Problem { check: number; message: string; }
export interface Report { problems: Problem[]; files: string[]; skipped: [string, string][]; outputs: string[]; }
export interface RunInfo { run_id: string; state: string; entries: number; attempt?: number; }

export function parseRunId(line: string): string | null {
  const m = /^RUN_ID ([0-9a-f]{32})\s*$/.exec(line);
  return m ? m[1] : null;
}

/** The report of `python -m client.cli --project DIR --list-only` is the last line of its output. */
export function parseReport(text: string): Report {
  const report = JSON.parse(text.trim().split("\n").pop() ?? "");
  if (!Array.isArray(report.problems)) throw new Error("not a report");
  return report;
}

export const problemLines = (problems: Problem[]) => problems.map((p) => `check ${p.check}: ${p.message}`);

/** Plain HTTP only on this PC: anywhere else the token must travel by HTTPS. */
export function checkAddress(server: string) {
  let url: URL | undefined;
  try { url = new URL(server); } catch { /* reported below */ }
  const local = url && (url.hostname === "localhost" || url.hostname === "[::1]" || /^127\.\d+\.\d+\.\d+$/.test(url.hostname));
  if (url && (url.protocol === "https:" || (url.protocol === "http:" && local))) return;
  throw new Error(`${server} is not allowed: a server on another PC must be reached with https://`);
}

/** fetch for a server with its own certificate: that certificate, and only it, is trusted. */
export function fetchTrusting(ca: string | Buffer): typeof fetch {
  return ((url: string, init: any = {}) => new Promise((resolve, reject) => {
    const req = https.request(url, { method: init.method, headers: init.headers, ca, agent: false }, (res) => {
      const parts: Buffer[] = [];
      res.on("data", (d) => parts.push(d));
      res.on("end", () => {
        const status = res.statusCode ?? 0;
        resolve({ ok: status >= 200 && status < 300, status, text: async () => Buffer.concat(parts).toString("utf8") });
      });
    });
    req.on("error", reject);
    if (init.body) req.write(init.body);
    req.end();
  })) as unknown as typeof fetch;
}

export class Api {
  readonly server: string;
  constructor(server: string, readonly token: string, private readonly f: typeof fetch = fetch, readonly certificate = "") {
    this.server = server.replace(/\/+$/, "");
    checkAddress(this.server);
  }
  async call(method: string, path: string, body?: unknown): Promise<any> {
    const r = await this.f(this.server + path, {
      method,
      headers: { Authorization: `Bearer ${this.token}`, "Content-Type": "application/json" },
      body: body ? JSON.stringify(body) : undefined,
    });
    const text = await r.text();
    let data: any;
    try { data = JSON.parse(text); } catch { data = text; }
    if (!r.ok) throw new Error(`${r.status}: ${data && data.detail ? data.detail : text}`);
    return data;
  }
  runs(): Promise<RunInfo[]> { return this.call("GET", "/runs"); }
  trace(id: string): Promise<any> { return this.call("GET", `/runs/${id}/trace`); }
  cancel(id: string, reason: string) { return this.call("POST", `/runs/${id}/cancel`, { reason }); }
  submit(id: string) { return this.call("POST", `/runs/${id}/submit`); }
  remove(id: string) { return this.call("POST", `/runs/${id}/delete`); }
}

export const esc = (s: unknown) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" } as Record<string, string>)[c]);

export const LABELS: Record<string, string> = {
  raw_checked: "Raw data checked against the public dataset",
  processed_by_locked_code: "Processed by the locked code (the replay repeats it)",
  processed_unverified: "Processed data, origin not checked",
};

/** The trace page: every recorded step in order, with the hashes that prove it. */
export function traceHtml(t: any): string {
  const s = t.summary;
  const row = (k: string, v: unknown) => (v === undefined || v === null || v === "" ? "" : `<tr><td>${esc(k)}</td><td><code>${esc(v)}</code></td></tr>`);
  const verdicts = (s.verdicts || []).map((v: any) =>
    `<li><b>${esc(v.result ?? v.kind)}</b>: ${esc(v.reason)} <small>(attempt ${esc(v.attempt)}, ${esc(v.seconds)} s)</small></li>`).join("");
  const files = Object.entries<any>(s.result_files || {}).map(([n, m]) =>
    `<tr><td>${esc(n)}</td><td><code>${esc(m.sha256.slice(0, 16))}…</code></td><td>${esc(m.size)}</td></tr>`).join("");
  const entries = t.entries.map((e: any) =>
    `<tr><td>${esc(e.seq)}</td><td>${esc(e.kind)}</td><td><code>${esc(e.payload_hash.slice(0, 16))}…</code></td><td><code>${esc(e.cid)}</code></td></tr>`).join("");
  const model = s.base_model ? `${s.base_model.hf_repo} @ ${String(s.base_model.commit).slice(0, 12)}` : s.base_model_sha256;
  const canSubmit = s.state === "finished", canDelete = ["finished", "closed", "checker_failed", "verdict"].includes(s.state);
  const flags = (s.flags || []).length ? `<p class="bad">Flags: ${esc(s.flags.join(", "))}. A flag is a note; it does not change the verdict.</p>` : "";
  return `<!DOCTYPE html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<style>body{font-family:var(--vscode-font-family);padding:12px 18px}table{border-collapse:collapse;width:100%;margin:6px 0 18px}td,th{border-bottom:1px solid var(--vscode-panel-border);padding:3px 8px;text-align:left;font-size:12px}
h2{margin:18px 0 4px;font-size:14px}code{font-family:var(--vscode-editor-font-family)}.ok{color:var(--vscode-testing-iconPassed)}.bad{color:var(--vscode-errorForeground)}button{margin-right:8px;padding:4px 12px}</style></head><body>
<h1 style="font-size:17px">Run <code>${esc(t.run_id)}</code> · <b>${esc(s.state)}</b></h1>
${s.attempts ? `<p>Attempt ${esc(s.attempt)} of ${esc(s.attempts)}</p>` : ""}
${s.replaced_by ? "<p>Replaced by a newer run. Its files were removed.</p>" : ""}
${s.state === "expired" ? "<p>Expired: nobody chose Submit or Delete in time. Its files were removed.</p>" : ""}
<p class="${t.chain_ok ? "ok" : "bad"}">Record check: ${esc(t.chain_message)}</p>
${s.closed_reason ? `<p class="bad">Closed: ${esc(s.closed_reason)}. A closed run cannot be resumed; start again from the beginning.</p>` : ""}
${flags}
<p>${canSubmit ? '<button data-a="submit">Submit for replay</button>' : ""}${canDelete ? '<button data-a="delete">Delete files</button>' : ""}<button data-a="refresh">Refresh</button></p>
${verdicts ? `<h2>Verdict</h2><ul>${verdicts}</ul>` : ""}
<h2>What was locked before training</h2><table>
${row("project", s.project && `${s.project.name} (${s.project.method})`)}${row("data origin", s.dataset_label && (LABELS[s.dataset_label] ?? s.dataset_label))}
${row("data sha256", s.dataset_sha256)}${row("code sha256", s.codebase_sha256)}${row("environment sha256", s.environment_sha256)}
${row("base model", model)}${row("seed", s.seed)}${row("drand round", s.drand_round)}</table>
<h2>Training</h2><p>${esc(s.log_pieces)} log pieces recorded</p>
<h2>Result files</h2><table><tr><th>file</th><th>sha256</th><th>bytes</th></tr>${files}</table>
<h2>Every entry on the record</h2><table><tr><th>#</th><th>kind</th><th>payload hash</th><th>IPFS CID</th></tr>${entries}</table>
<script>const vs = acquireVsCodeApi(); document.addEventListener("click", (e) => { const a = e.target && e.target.dataset && e.target.dataset.a; if (a) vs.postMessage({ action: a }); });</script></body></html>`;
}
