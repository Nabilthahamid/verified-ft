"use strict";
// The read-only viewer on the run page: data rows, code files, loss curve and log, results, and what went to IPFS.
const VIEWER = (() => {
  const E = (s) => VFT.esc(s);
  const TABS = [["data", "Data"], ["code", "Code"], ["training", "Training"], ["results", "Results"], ["ipfs", "Sent to IPFS"]];
  const size = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`);
  const inside = (path) => path.replace(/^[a-z]+\//, "");          // without the "code/" or "data/" in front
  let root, run, tab = null;

  const get = (path) => VFT.api(`/runs/${run}/${path}`);

  function mount(element, runId) {
    root = element; run = runId;
    root.innerHTML = `<h2 style="margin-top:36px">Look inside</h2><p class="sub" style="margin-bottom:14px">Everything here is read only. Nothing can be edited.</p>
      <div class="tabs">${TABS.map(([k, name]) => `<button data-tab="${k}">${name}</button>`).join("")}</div><div id="pane"><div class="empty">Pick what to look at.</div></div>`;
    root.querySelectorAll("[data-tab]").forEach((b) => (b.onclick = () => open(b.dataset.tab)));
  }

  async function open(name) {
    tab = name;
    root.querySelectorAll("[data-tab]").forEach((b) => b.classList.toggle("on", b.dataset.tab === name));
    show('<div class="empty">Loading…</div>');
    try { await { data, code, training, results, ipfs }[name](); }
    catch (e) { if (tab === name) show(`<div class="note">${E(e.message)}</div>`); }
  }

  const pane = () => root.querySelector("#pane");
  const show = (html) => { pane().innerHTML = html; };

  function fileTable(files) {
    return `<div class="tbl"><table><tr><th>File</th><th>Size</th><th>SHA-256</th></tr>${files.map((f) =>
      `<tr><td><a href="#" data-file="${E(f.path)}">${E(inside(f.path))}</a></td><td>${size(f.size)}</td><td><span class="mono">${E(f.sha256.slice(0, 16))}…</span></td></tr>`).join("")}</table></div><div id="open"></div>`;
  }

  function wireFiles() {
    pane().querySelectorAll("[data-file]").forEach((a) => (a.onclick = async (ev) => {
      ev.preventDefault();
      const path = a.dataset.file, box = pane().querySelector("#open");
      try {
        if (path.startsWith("data/") && path.endsWith(".jsonl")) { await rows(path, 0, box); return; }
        const f = await get("file?path=" + encodeURIComponent(path));
        box.innerHTML = `<h3 style="margin-top:22px">${E(inside(path))}</h3>` + (f.text === null
          ? `<div class="note">Not a text file (${size(f.size)}). SHA-256 <span class="mono">${E(f.sha256)}</span></div>`
          : `<pre class="code" style="max-height:460px">${E(f.text)}</pre>${f.cut ? "<p class='sub'>Only the beginning is shown.</p>" : ""}`);
      } catch (e) { box.innerHTML = `<div class="note bad">${E(e.message)}</div>`; }
    }));
  }

  async function list(groups) {
    const { files } = await get("contents");
    return files.filter((f) => groups.some((g) => f.path.startsWith(g + "/")));
  }

  async function data() {
    const files = await list(["data"]);
    if (tab !== "data") return;
    show(files.length ? fileTable(files) : '<div class="empty">No data files.</div>');
    wireFiles();
    const first = files.find((f) => f.path.endsWith("train.jsonl")) || files.find((f) => f.path.endsWith(".jsonl"));
    if (first) await rows(first.path, 0, pane().querySelector("#open"));
  }

  async function rows(path, offset, box) {
    const r = await get(`rows?path=${encodeURIComponent(path)}&offset=${offset}&limit=20`);
    const f = r.facts, tile = (value, text) => `<div class="stat"><b>${E(value)}</b><span>${E(text)}</span></div>`;
    box.innerHTML = `<h3 style="margin-top:22px">${E(inside(path))}</h3>
      <p class="sub" style="margin-bottom:10px">Counted by the server from the locked file.</p>
      <div class="stats">${tile(f.rows, "rows")}${tile(`${f.shortest} to ${f.longest}`, "characters per row")}${tile(f.duplicates, "repeated rows")}${tile((f.ascii_share * 100).toFixed(1) + "%", "rows in plain ASCII")}${tile(f.different_answers, "different answers")}</div>
      ${f.common_answers.length ? `<p>Most common answers: ${f.common_answers.map(([a, n]) => `<code>${E(a)}</code> ×${E(n)}`).join(", ")}</p>` : ""}
      <div class="tbl"><table><tr><th>#</th><th>Row</th></tr>${r.rows.map((line, i) => `<tr><td>${offset + i + 1}</td><td><span class="mono" style="word-break:break-all">${E(line)}</span></td></tr>`).join("")}</table></div>
      <div class="bar"><button class="btn alt sm" data-p="${offset - 20}" ${offset ? "" : "disabled"}>Previous</button><button class="btn alt sm" data-p="${offset + 20}" ${offset + 20 < r.total ? "" : "disabled"}>Next</button><span class="sub" style="margin:0">rows ${r.total ? offset + 1 : 0} to ${Math.min(offset + 20, r.total)} of ${r.total}</span></div>`;
    box.querySelectorAll("[data-p]").forEach((b) => (b.onclick = () => rows(path, Math.max(0, Number(b.dataset.p)), box)));
  }

  async function code() {
    const files = await list(["code"]);
    if (tab !== "code") return;
    show(files.length ? fileTable(files) : '<div class="empty">No code files.</div>');
    wireFiles();
  }

  async function results() {
    const files = await list(["result"]);
    if (tab !== "results") return;
    show(files.length ? `<div class="note">Metrics your code wrote are shown as "user supplied, not checked". The replay compares <code>outputs/final</code> only.</div>${fileTable(files)}` : '<div class="empty">No result files yet.</div>');
    wireFiles();
  }

  async function training() {
    const l = await get("logs");
    if (tab !== "training") return;
    show(`${l.alarms.length ? `<div class="note"><b>Alarms during the run:</b><br>${l.alarms.map((a) => `${E(a.flag)}${a.detail ? ": " + E(a.detail) : ""}`).join("<br>")}</div>` : ""}
      ${l.losses.length > 1 ? '<h3>Training loss</h3><p class="sub" style="margin-bottom:8px">As reported by the training code. Not checked.</p><div id="chart" class="card" style="padding:14px"></div>' : '<div class="empty">No loss values in the log.</div>'}
      <h3 style="margin-top:24px">Log</h3><p class="sub" style="margin-bottom:8px">${E(l.total)} line(s).</p>
      <pre class="code" style="max-height:360px">${E(l.lines.slice(-300).join("\n") || "(empty)")}</pre>`);
    if (l.losses.length > 1) chart(pane().querySelector("#chart"), l.losses);
  }

  // One line, one color, no legend: the title names it. Hover shows the exact value.
  function chart(box, points) {
    const W = 760, H = 260, L = 56, R = 14, T = 12, B = 30;
    const xs = points.map((p) => p[0]), ys = points.map((p) => p[1]);
    const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(0, ...ys), y1 = Math.max(...ys) || 1;
    const X = (v) => L + ((v - x0) / (x1 - x0 || 1)) * (W - L - R), Y = (v) => T + (1 - (v - y0) / (y1 - y0 || 1)) * (H - T - B);
    const num = (v) => (Math.abs(v) >= 100 ? v.toFixed(0) : Math.abs(v) >= 1 ? v.toFixed(2) : v.toPrecision(2));
    const grid = [0, 0.25, 0.5, 0.75, 1].map((f) => { const v = y0 + f * (y1 - y0);
      return `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--line)"/><text x="${L - 8}" y="${Y(v) + 4}" text-anchor="end" font-size="11" fill="var(--mute)">${num(v)}</text>`; }).join("");
    box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Training loss from ${num(ys[0])} at step ${x0} to ${num(ys[ys.length - 1])} at step ${x1}">${grid}
      <text x="${L}" y="${H - 8}" font-size="11" fill="var(--mute)">step ${E(x0)}</text><text x="${W - R}" y="${H - 8}" text-anchor="end" font-size="11" fill="var(--mute)">step ${E(x1)}</text>
      <path d="${points.map((p, i) => `${i ? "L" : "M"}${X(p[0]).toFixed(1)} ${Y(p[1]).toFixed(1)}`).join("")}" fill="none" stroke="var(--brand)" stroke-width="2" stroke-linejoin="round"/>
      <line id="cross" y1="${T}" y2="${H - B}" stroke="var(--mute)" visibility="hidden"/><circle id="dot" r="4.5" fill="var(--brand)" stroke="#fff" stroke-width="2" visibility="hidden"/></svg>
      <div id="tip" class="sub" style="margin:4px 0 0;font-size:13px;min-height:20px">Move over the chart to read a value.</div>`;
    const svg = box.querySelector("svg"), cross = box.querySelector("#cross"), dot = box.querySelector("#dot"), tip = box.querySelector("#tip");
    svg.onmousemove = (ev) => {
      const r = svg.getBoundingClientRect(), at = x0 + ((((ev.clientX - r.left) / r.width) * W - L) / (W - L - R)) * (x1 - x0);
      const p = points.reduce((a, b) => (Math.abs(b[0] - at) < Math.abs(a[0] - at) ? b : a));
      cross.setAttribute("x1", X(p[0])); cross.setAttribute("x2", X(p[0])); dot.setAttribute("cx", X(p[0])); dot.setAttribute("cy", Y(p[1]));
      cross.setAttribute("visibility", "visible"); dot.setAttribute("visibility", "visible");
      tip.textContent = `step ${p[0]}: loss ${p[1]}`;
    };
  }

  async function blockOf(rootCid, cid) {
    const r = await fetch(`/runs/${run}/block/${rootCid}?cid=${cid}`, { headers: { Authorization: "Bearer " + VFT.token() } });
    if (!r.ok) throw new Error(r.status === 410 ? "not stored any more" : `the server answered ${r.status}`);
    return new Uint8Array(await r.arrayBuffer());
  }

  async function ipfs() {
    const { stored } = await get("stored");
    if (tab !== "ipfs") return;
    show(`<div class="note info">Each address is made from the content stored under it. <b>Check all</b> downloads the stored bytes into your browser and compares them, so you do not have to trust this page's server. Files are stored encrypted.</div>
      <div class="bar"><button class="btn" id="check">Check all ${stored.length} addresses</button><b id="sum"></b></div>
      <div class="tbl"><table><tr><th>What</th><th>Address (CID)</th><th>Check</th></tr>${stored.map((s, i) =>
        `<tr><td>${E(s.what)}</td><td><span class="mono" style="word-break:break-all">${E(s.cid)}</span></td><td id="c${i}">not checked</td></tr>`).join("")}</table></div>`);
    pane().querySelector("#check").onclick = async (ev) => {
      if (!(window.crypto && crypto.subtle)) { pane().querySelector("#sum").textContent = "This browser only checks over https or on the server's own PC."; return; }
      ev.target.disabled = true;
      let good = 0, bad = 0, gone = 0;
      for (const [i, s] of stored.entries()) {
        const cell = pane().querySelector("#c" + i);
        if (!cell) return;                                  // the user opened another tab
        cell.textContent = "checking…";
        try {
          const found = await CID.verify(s.cid, (c) => blockOf(s.cid, c));
          if (s.payload_hash && (found.blocks !== 1 || found.sha256 !== s.payload_hash)) throw new Error("the content differs from the hash on the blockchain record");
          cell.innerHTML = `<span class="badge ok">matches</span>`; good += 1;
        } catch (e) {
          const removed = e.message === "not stored any more";
          cell.innerHTML = `<span class="badge ${removed ? "gray" : "bad"}">${E(e.message)}</span>`;
          if (removed) gone += 1; else bad += 1;
        }
      }
      pane().querySelector("#sum").textContent = `${good} match, ${bad} do not match${gone ? `, ${gone} removed` : ""}.`;
      ev.target.disabled = false;
    };
  }

  return { mount };
})();
