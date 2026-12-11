"use strict";
// Logic with no VS Code in it, so it can be tested with plain Node (node --test test).
const PRESETS = [
  { label: "Keep all rows", detail: "no filter", build: () => [] },
  { label: "Maximum output length", detail: "drop rows whose output is longer than N characters", ask: "Maximum output characters", build: (v) => [{ type: "max_output_chars", value: Number(v) }] },
  { label: "Minimum output length", detail: "drop rows whose output is shorter than N characters", ask: "Minimum output characters", build: (v) => [{ type: "min_output_chars", value: Number(v) }] },
  { label: "Drop duplicate instructions", detail: "keep the first row of each instruction", build: () => [{ type: "drop_duplicates", field: "instruction" }] },
  { label: "Mostly ASCII text", detail: "rough language filter: keep rows that are at least 90% plain ASCII", build: () => [{ type: "ascii_ratio_min", value: 0.9 }] },
  { label: "Keep a fraction", detail: "keep about N (0 to 1) of the rows, chosen by a hash of their content", ask: "Fraction to keep (0 to 1)", build: (v) => [{ type: "keep_fraction", value: Number(v) }] },
  { label: "Only these labels", detail: "keep rows whose output is one of a list (classification data)", ask: "Labels, separated by commas", build: (v) => [{ type: "label_in", values: String(v).split(",").map((x) => x.trim()).filter(Boolean) }] },
];

function buildSpec(filters) { return JSON.stringify({ filters }, null, 1); }

function parseRunId(line) { const m = /^RUN_ID ([0-9a-f]{32})\s*$/.exec(line); return m ? m[1] : null; }

class Api {
  constructor(server, token, fetchImpl) { this.server = server.replace(/\/+$/, ""); this.token = token; this.f = fetchImpl || globalThis.fetch; }
  async call(method, path, body) {
    const r = await this.f(this.server + path, { method, headers: { Authorization: `Bearer ${this.token}`, "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
    const text = await r.text(); let data; try { data = JSON.parse(text); } catch { data = text; }
    if (!r.ok) throw new Error(`${r.status}: ${data && data.detail ? data.detail : text}`);
    return data;
  }
  runs() { return this.call("GET", "/runs"); }
  trace(id) { return this.call("GET", `/runs/${id}/trace`); }
  cancel(id, reason) { return this.call("POST", `/runs/${id}/cancel`, { reason }); }
  submit(id) { return this.call("POST", `/runs/${id}/submit`); }
  remove(id) { return this.call("POST", `/runs/${id}/delete`); }
}

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// The trace page: every recorded step in the order it happened, with the hashes that prove it.
function traceHtml(t) {
  const s = t.summary, row = (k, v) => `<tr><td>${esc(k)}</td><td><code>${esc(v)}</code></td></tr>`;
  const verdicts = (s.verdicts || []).map((v) => `<li><b>${esc(v.kind)}</b>: ${esc(v.result)} — ${esc(v.reason)} <small>(attempt ${esc(v.attempt)}, ${esc(v.seconds)} s)</small></li>`).join("");
  const cps = (s.checkpoints || []).map((c) => `<tr><td>${esc(c.step)}</td><td><code>${esc(c.adapter.slice(0, 16))}…</code></td><td><code>${esc(c.optimizer.slice(0, 16))}…</code></td></tr>`).join("");
  const files = Object.entries(s.result_files || {}).map(([n, m]) => `<tr><td>${esc(n)}</td><td><code>${esc(m.sha256.slice(0, 16))}…</code></td><td>${esc(m.size)}</td></tr>`).join("");
  const entries = t.entries.map((e) => `<tr><td>${esc(e.seq)}</td><td>${esc(e.kind)}</td><td><code>${esc(e.payload_hash.slice(0, 16))}…</code></td><td><code>${esc(e.cid)}</code></td></tr>`).join("");
  const canSubmit = s.state === "finished", canDelete = ["finished", "closed", "checker_failed", "verdict"].includes(s.state);
  return `<!DOCTYPE html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<style>body{font-family:var(--vscode-font-family);padding:12px 18px}table{border-collapse:collapse;width:100%;margin:6px 0 18px}td,th{border-bottom:1px solid var(--vscode-panel-border);padding:3px 8px;text-align:left;font-size:12px}
h2{margin:18px 0 4px;font-size:14px}code{font-family:var(--vscode-editor-font-family)}.ok{color:var(--vscode-testing-iconPassed)}.bad{color:var(--vscode-errorForeground)}button{margin-right:8px;padding:4px 12px}</style></head><body>
<h1 style="font-size:17px">Run <code>${esc(t.run_id)}</code> · <b>${esc(s.state)}</b></h1>
<p class="${t.chain_ok ? "ok" : "bad"}">Record check: ${esc(t.chain_message)}</p>
${s.closed_reason ? `<p class="bad">Closed: ${esc(s.closed_reason)}. A closed run cannot be resumed; start again from the beginning.</p>` : ""}
<p>${canSubmit ? '<button data-a="submit">Submit for replay</button>' : ""}${canDelete ? '<button data-a="delete">Delete files</button>' : ""}<button data-a="refresh">Refresh</button></p>
${verdicts ? `<h2>Verdict</h2><ul>${verdicts}</ul>` : ""}
<h2>What was locked before training</h2><table>
${row("dataset sha256", s.dataset_sha256)}${row("codebase sha256", s.codebase_sha256)}${row("environment sha256", s.environment_sha256)}
${row("data filter", s.filter && s.filter.kind === "menu" ? JSON.stringify(s.filter.spec) : (s.filter && s.filter.kind) || "")}
${row("rows kept", `${s.rows_kept ?? "?"} of ${s.dataset_rows ?? "?"} (${s.share_kept != null ? (s.share_kept * 100).toFixed(1) : "?"}%)`)}
${row("settings", JSON.stringify(s.settings))}${row("trainer sha256", s.trainer_sha256)}${row("base model sha256", s.base_model_sha256)}
${row("seed", s.seed)}${row("drand round", s.drand_round)}</table>
<h2>Training</h2><p>${esc(s.log_pieces)} log pieces recorded · ${(s.checkpoints || []).length} checkpoints</p>
<table><tr><th>step</th><th>adapter hash</th><th>optimizer hash</th></tr>${cps}</table>
<h2>Result files</h2><table><tr><th>file</th><th>sha256</th><th>bytes</th></tr>${files}</table>
<h2>Every entry on the record</h2><table><tr><th>#</th><th>kind</th><th>payload hash</th><th>IPFS CID</th></tr>${entries}</table>
<script>const vs = acquireVsCodeApi(); document.addEventListener("click", (e) => { const a = e.target && e.target.dataset && e.target.dataset.a; if (a) vs.postMessage({ action: a }); });</script></body></html>`;
}

module.exports = { PRESETS, buildSpec, parseRunId, Api, traceHtml, esc };
