"use strict";
// Shared code for every page. No outside libraries, no network calls except to this server.
const VFT = (() => {
  const LINKS = [["/", "Home"], ["/how", "How it works"], ["/start", "Get started"], ["/rules", "Rules and limits"], ["/runs", "Dashboard"], ["/governance", "Rules by vote"], ["/models", "Shared model"], ["/gate", "Ask the model"], ["/register", "Sign up"], ["/account", "Account"]];
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  // /runs#token=... saves the token once and removes it from the address bar.
  const m = location.hash.match(/token=([^&]+)/);
  if (m) { localStorage.setItem("vft_token", decodeURIComponent(m[1])); history.replaceState(null, "", location.pathname + location.search); }
  const token = () => localStorage.getItem("vft_token") || "";
  const setToken = (t) => localStorage.setItem("vft_token", t.trim());
  const signOut = () => { localStorage.removeItem("vft_token"); location.href = "/runs"; };

  async function api(path, method, body) {
    const r = await fetch(path, { method: method || "GET", headers: { Authorization: "Bearer " + token(), Accept: "application/json", ...(body ? { "Content-Type": "application/json" } : {}) }, body: body ? JSON.stringify(body) : undefined });
    const text = await r.text(); let data; try { data = JSON.parse(text); } catch { data = text; }
    if (!r.ok) { const e = new Error((data && data.detail) || text || r.status); e.status = r.status; throw e; }
    return data;
  }

  const OPEN = ["started", "locked", "rows_picked", "seed_made", "log_piece"];
  const STEPS = [["started", "Started"], ["locked", "Project locked"], ["rows_picked", "Data recorded"], ["seed_made", "Seed made"], ["training", "Training"], ["finished", "Finished"], ["submitted", "Submitted"], ["verdict", "Verdict"]];
  const LABEL = { started: "Started", locked: "Locked", rows_picked: "Data recorded", seed_made: "Seed made", log_piece: "Training", finished: "Finished", submitted: "Replaying", verdict: "Verdict", closed: "Closed", checker_failed: "Checker failed", deleted: "Deleted", superseded: "Replaced by a newer run", expired: "Expired" };
  // only "reject" counts against the user, so it is the only result shown as bad
  const RESULT = { accept: "Accepted", reject: "Rejected", unsupported: "Could not be checked", environment_mismatch: "Server software changed" };
  const DATA = { raw_checked: "Raw data checked against the public dataset", processed_by_locked_code: "Processed by the locked code (the replay repeats it)", processed_unverified: "Processed data, origin not checked" };
  function badge(state, result) {
    let c = "";
    if (state === "verdict") c = result === "accept" ? "ok" : result === "reject" ? "bad" : "warn";
    else if (state === "closed") c = "bad"; else if (state === "checker_failed") c = "warn"; else if (["deleted", "superseded", "expired"].includes(state)) c = "gray"; else if (state === "finished") c = "ok";
    const name = state === "verdict" && result ? (RESULT[result] || result) : (LABEL[state] || state);
    return `<span class="badge ${c}">${esc(name)}</span>`;
  }
  const short = (h, n = 14) => (h ? esc(String(h).slice(0, n)) + "…" : "");
  const copy = (txt, btn) => { navigator.clipboard && navigator.clipboard.writeText(txt); if (btn) { btn.textContent = "copied"; setTimeout(() => (btn.textContent = "copy"), 1200); } };

  const saveToken = (t) => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([t + "\n"], { type: "text/plain" }));
    a.download = "verified-ft-token.txt"; a.click(); URL.revokeObjectURL(a.href);
  };

  function chrome(active) {
    const logo = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2l8 3v6c0 5-3.5 9-8 11-4.5-2-8-6-8-11V5z"/><path d="M8 12l3 3 5-6"/></svg>`;
    document.body.insertAdjacentHTML("afterbegin", `<header class="nav"><div class="wrap"><a class="logo" href="/">${logo}Verified Fine-Tuning</a><nav class="links">${LINKS.map(([h, t]) => `<a href="${h}" class="${h === active ? "on" : ""}">${t}</a>`).join("")}</nav></div></header>`);
    document.body.insertAdjacentHTML("beforeend", `<footer><div class="wrap"><span>Verified Fine-Tuning · every training run locked, recorded and replayed.</span><span>Inputs and verdicts are recorded on a blockchain, and checking is automatic. <a href="/rules">Read the limits</a>.</span></div></footer>`);
  }
  return { esc, token, setToken, signOut, api, OPEN, STEPS, LABEL, RESULT, DATA, badge, short, copy, saveToken, chrome };
})();
