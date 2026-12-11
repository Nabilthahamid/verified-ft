"use strict";
const test = require("node:test");
const assert = require("node:assert");
const http = require("node:http");
const { PRESETS, buildSpec, parseRunId, Api, traceHtml, esc } = require("../lib");

test("run id line is parsed, nothing else is", () => {
  assert.strictEqual(parseRunId("RUN_ID " + "ab".repeat(16)), "ab".repeat(16));
  for (const bad of ["RUN_ID abc", "run_id " + "ab".repeat(16), "Training started.", "RUN_ID " + "zz".repeat(16)]) assert.strictEqual(parseRunId(bad), null);
});

test("presets build specs the server accepts", () => {
  const spec = JSON.parse(buildSpec([...PRESETS[1].build("500"), ...PRESETS[3].build(), ...PRESETS[5].build("0.8"), ...PRESETS[6].build("a, b ,")]));
  assert.deepStrictEqual(spec.filters, [{ type: "max_output_chars", value: 500 }, { type: "drop_duplicates", field: "instruction" }, { type: "keep_fraction", value: 0.8 }, { type: "label_in", values: ["a", "b"] }]);
  assert.deepStrictEqual(JSON.parse(buildSpec(PRESETS[0].build())), { filters: [] });
});

test("html is escaped", () => { assert.strictEqual(esc('<img src=x onerror="1">'), "&lt;img src=x onerror=&quot;1&quot;&gt;"); });

test("trace page shows state, hashes, verdict and escapes server text", () => {
  const t = { run_id: "r1", chain_ok: true, chain_message: "all 3 entries match", entries: [{ seq: 1, kind: "started", payload_hash: "a".repeat(64), cid: "mem1", payload: {} }],
    summary: { state: "verdict", dataset_sha256: "d".repeat(64), codebase_sha256: "c".repeat(64), environment_sha256: "e".repeat(64), filter: { kind: "menu", spec: { filters: [] } },
      rows_kept: 90, dataset_rows: 100, share_kept: 0.9, settings: { steps: 10 }, trainer_sha256: "t", base_model_sha256: "m", seed: "s", drand_round: 5, log_pieces: 3,
      checkpoints: [{ step: 10, adapter: "1".repeat(64), optimizer: "2".repeat(64) }], result_files: { "manifest.json": { sha256: "f".repeat(64), size: 9 } },
      verdicts: [{ kind: "verdict", result: "accept", reason: "<script>x</script>", attempt: 1, seconds: 2 }] } };
  const h = traceHtml(t);
  assert.match(h, /verdict/); assert.match(h, /90 of 100 \(90\.0%\)/); assert.match(h, /accept/); assert.ok(!h.includes("<script>x</script>"));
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
