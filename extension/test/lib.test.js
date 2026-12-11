"use strict";
const test = require("node:test");
const assert = require("node:assert");
const http = require("node:http");
const { parseRunId, parseReport, problemLines, Api, traceHtml, esc } = require("../out/lib");

test("run id line is parsed, nothing else is", () => {
  assert.strictEqual(parseRunId("RUN_ID " + "ab".repeat(16)), "ab".repeat(16));
  for (const bad of ["RUN_ID abc", "run_id " + "ab".repeat(16), "Training started.", "RUN_ID " + "zz".repeat(16)]) assert.strictEqual(parseRunId(bad), null);
});

test("the structure report is read from the last line, problems are listed", () => {
  const r = parseReport('some warning\n{"problems":[{"check":3,"message":"requirements.txt is missing"}],"files":[],"skipped":[],"outputs":[]}\n');
  assert.deepStrictEqual(problemLines(r.problems), ["check 3: requirements.txt is missing"]);
  assert.throws(() => parseReport("Traceback"));
});

test("html is escaped", () => { assert.strictEqual(esc('<img src=x onerror="1">'), "&lt;img src=x onerror=&quot;1&quot;&gt;"); });

test("trace page shows state, label, flags, verdict and escapes server text", () => {
  const t = { run_id: "r1", chain_ok: true, chain_message: "all 3 entries match", entries: [{ seq: 1, kind: "started", payload_hash: "a".repeat(64), cid: "mem1", payload: {} }],
    summary: { state: "verdict", dataset_label: "processed_unverified", project: { name: "demo", method: "lora" }, base_model: { hf_repo: "org/m", commit: "1".repeat(40) },
      flags: ["workspace_changed_during_run"], log_pieces: 3, result_files: { "final/a.json": { sha256: "f".repeat(64), size: 9 } },
      verdicts: [{ kind: "verdict", result: "unsupported", reason: "<script>x</script>", attempt: 1, seconds: 2 }] } };
  const h = traceHtml(t);
  assert.match(h, /unsupported/); assert.match(h, /origin not checked/); assert.match(h, /workspace_changed_during_run/); assert.match(h, /org\/m @ 111111111111/);
  assert.ok(!h.includes("<script>x</script>"));
  assert.ok(!h.includes("Submit for replay"), "no Submit button after a verdict"); assert.match(h, /Delete files/);
  t.summary.state = "finished"; assert.match(traceHtml(t), /Submit for replay/);
  t.summary.state = "closed"; t.summary.closed_reason = "cancelled"; assert.match(traceHtml(t), /cannot be resumed/);
});

test("Api sends the token, parses errors", async () => {
  const seen = [];
  const srv = http.createServer((req, res) => {
    let body = ""; req.on("data", (d) => (body += d)); req.on("end", () => {
      seen.push([req.method, req.url, req.headers.authorization, body]);
      if (req.url === "/runs/bad/trace") { res.writeHead(404); res.end(JSON.stringify({ detail: "no such run" })); return; }
      res.writeHead(200); res.end(JSON.stringify([{ run_id: "x" }]));
    });
  });
  await new Promise((r) => srv.listen(0, r));
  const api = new Api(`http://127.0.0.1:${srv.address().port}/`, "tok");
  assert.deepStrictEqual(await api.runs(), [{ run_id: "x" }]);
  await api.cancel("x", "why"); await api.submit("x"); await api.remove("x");
  await assert.rejects(api.trace("bad"), /404: no such run/);
  assert.deepStrictEqual(seen[0], ["GET", "/runs", "Bearer tok", ""]);
  assert.strictEqual(seen[1][3], JSON.stringify({ reason: "why" })); assert.strictEqual(seen[2][1], "/runs/x/submit"); assert.strictEqual(seen[3][1], "/runs/x/delete");
  srv.close();
});
