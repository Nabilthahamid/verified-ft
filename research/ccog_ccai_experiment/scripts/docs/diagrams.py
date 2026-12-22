"""Architecture diagrams for the system reference PDF. Each one is a standalone SVG (own styles, light theme)."""
import html, pathlib

OUT = pathlib.Path(__file__).resolve().parents[2] / "results" / "figures" / "arch"
OUT.mkdir(parents=True, exist_ok=True)
e = html.escape

STYLE = """
text{font-family:'Segoe UI',Calibri,sans-serif;fill:#14212b}
.t{font-weight:700;font-size:13px}.l{font-size:11.5px}.s{font-size:10.5px}.lab{font-size:10.5px;fill:#33424d}
.lt{font-weight:700;font-size:14px;fill:#0b3d75}
.n{fill:#fff;stroke:#14212b;stroke-width:1.1}.hl{fill:#eaf1fb;stroke:#257de0;stroke-width:1.3}
.st{fill:#fff7e8;stroke:#a8551b;stroke-width:1.2}.ex{fill:#f4f4f4;stroke:#777;stroke-width:1.1;stroke-dasharray:5 3}
.ok{fill:#e8f7f2;stroke:#00a37a;stroke-width:1.3}.bad{fill:#fdeeee;stroke:#c0392b;stroke-width:1.3}
.lane{fill:#f5f8fb;stroke:#b9c6d2;stroke-width:1}
.f{fill:none;stroke:#14212b;stroke-width:1.5}.p{fill:none;stroke:#d6127e;stroke-width:1.8}
.d{fill:none;stroke:#a8551b;stroke-width:1.6;stroke-dasharray:6 4}.g{fill:none;stroke:#888;stroke-width:1.2;stroke-dasharray:4 3}
.fh{fill:#14212b}.ph{fill:#d6127e}.dh{fill:#a8551b}.gh{fill:#888}
"""


class D:
    def __init__(self, w, h, label):
        self.w, self.h, self.o = w, h, []
        self.label = label

    def lane(self, x, y, w, h, title):
        self.o.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" class="lane"/>')
        self.o.append(f'<text x="{x + 14}" y="{y + 24}" class="lt">{e(title)}</text>')

    def box(self, x, y, w, h, title, lines=(), kind="n", center=False):
        self.o.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="7" class="{kind}"/>')
        if center:
            n = 1 + len(lines)
            y0 = y + h / 2 - (n - 1) * 7.5 + 4
            self.o.append(f'<text x="{x + w / 2}" y="{y0}" class="t" text-anchor="middle">{e(title)}</text>')
            for i, ln in enumerate(lines):
                self.o.append(f'<text x="{x + w / 2}" y="{y0 + 15 * (i + 1)}" class="s" text-anchor="middle">{e(ln)}</text>')
        else:
            self.o.append(f'<text x="{x + 10}" y="{y + 19}" class="t">{e(title)}</text>')
            for i, ln in enumerate(lines):
                self.o.append(f'<text x="{x + 10}" y="{y + 37 + i * 15}" class="l">{e(ln)}</text>')

    def arrow(self, pts, cls="f", label=None, at=None, anchor="middle", both=False):
        d = "M" + " L".join(f"{x},{y}" for x, y in pts)
        start = f' marker-start="url(#m{cls})"' if both else ""
        self.o.append(f'<path d="{d}" class="{cls}" marker-end="url(#m{cls})"{start}/>')
        if label:
            lx, ly = at
            for i, part in enumerate(label.split("\n")):
                self.o.append(f'<text x="{lx}" y="{ly + i * 13}" class="lab" text-anchor="{anchor}">{e(part)}</text>')

    def text(self, x, y, s, cls="l", anchor="start"):
        self.o.append(f'<text x="{x}" y="{y}" class="{cls}" text-anchor="{anchor}">{e(s)}</text>')

    def save(self, name):
        marks = "".join(f'<marker id="m{k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" '
                        f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" class="{k}h"/></marker>' for k in "fpdg")
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" role="img" aria-label="{e(self.label)}">'
               f'<style>{STYLE}</style><rect width="{self.w}" height="{self.h}" fill="#fff"/><defs>{marks}</defs>'
               + "".join(self.o) + "</svg>")
        p = OUT / f"{name}.svg"
        p.write_text(svg, encoding="utf-8")
        return p


def deployment():
    d = D(1240, 830, "Deployment: what runs on the user's PC, on the server PC, on the local nodes and outside")
    d.lane(20, 20, 310, 640, "User's PC (one per team)")
    d.box(40, 60, 270, 82, "VS Code extension", ["Train · Cancel · side panel", "alarms (flags only)", "extension/"])
    d.box(40, 182, 270, 98, "Client", ["checks the project (10 checks),", "sends it, trains on a private", "copy, streams the log", "client/"])
    d.box(40, 320, 270, 82, "Training process", ["python src/train.py", "team GPU · VFT_SEED · fp32", "deterministic settings"])
    d.box(40, 442, 270, 82, "Project folder", ["vft.json · configs/ · src/", "data/ · outputs/final/", "templates/vft-project-template"])
    d.box(40, 564, 270, 76, "Keys on this PC", ["member token (website, API)", "team key (signs rule votes)"], kind="st")
    d.arrow([(175, 142), (175, 180)], label="Train", at=(185, 166), anchor="start")
    d.arrow([(175, 280), (175, 318)], label="starts", at=(185, 304), anchor="start")
    d.arrow([(175, 402), (175, 440)], label="reads data,\nwrites outputs", at=(185, 418), anchor="start")

    d.lane(360, 20, 480, 790, "Server PC (one operator)")
    d.box(380, 52, 440, 98, "Web server  ·  port 8000", ["FastAPI app and the website pages  ·  server/app.py", "token check on every route", "← HTTPS + token from the client: runs, logs, model download"], kind="hl")
    d.box(380, 182, 212, 98, "Service: run rules", ["lock, seed, record entries", "replay queue (one at a time)", "service.py · project_flow.py"])
    d.box(608, 182, 212, 98, "Replay jail", ["Windows AppContainer", "+ Job Object; no network;", "own folder only · sandbox/"])
    d.box(380, 310, 212, 98, "Governance relay", ["checks and forwards signed", "proposals and votes; runs", "finish / activate · governance.py"])
    d.box(608, 310, 212, 98, "Model versions", ["exact LoRA merge, manifest,", "downloads for members", "model_gov.py · model_version.py"])
    d.box(380, 438, 212, 98, "Constitution checker", ["CCOG on accepted runs", "held-out suite per version", "gate/model_check.py"])
    d.box(608, 438, 212, 98, "Selection", ["80 capability items, rule,", "selection key, certificate", "selection.py · capability.py"])
    d.box(380, 566, 212, 98, "Output gate", ["policy loader + canaries", "strict reader · audit log", "gate/pipeline.py, loader.py"])
    d.box(608, 566, 212, 98, "Judge server  ·  port 8011", ["Nemotron 3.5 Content Safety", "own Python env, bf16", "gate/judge_server.py"], kind="hl")
    d.box(380, 694, 440, 96, "Hash-chained files (no database)", ["invites · checks.jsonl · selections.jsonl · gate audit log", "each line holds the hash of the line before it;", "the newest hash (the head) is anchored on the chain"], kind="st")
    d.arrow([(560, 150), (560, 180)])
    d.arrow([(592, 231), (606, 231)])
    d.arrow([(592, 615), (606, 615)], label="", at=(0, 0))
    d.arrow([(592, 470), (600, 470), (600, 560), (650, 560), (650, 564)], cls="g")
    d.text(700, 557, "uses the same judge", "s")
    d.arrow([(310, 231), (345, 231), (345, 101), (378, 101)], both=True)

    d.lane(870, 20, 350, 450, "Local nodes (listen on 127.0.0.1)")
    d.box(890, 60, 310, 162, "Anvil chain  ·  port 8545", ["chain id 31337 (local Ethereum)", "RunRecord.sol: run entries", "Governance.sol #1: rules contract", "Governance.sol #2: model contract", "solc 0.8.30, evm paris, optimizer 200", "state saved to chain.json"], kind="st")
    d.box(890, 250, 310, 130, "Kubo IPFS  ·  port 5001", ["offline daemon, no gateway, no swarm", "encrypted run files (key per run),", "constitutions, suites, version files,", "log copies (hashes only)"], kind="st")
    d.text(890, 410, "Only the server writes to the chain. Anyone", "s")
    d.text(890, 425, "with the address can read it and check it.", "s")
    d.arrow([(840, 140), (888, 140)], label="entries,\nanchors", at=(864, 112))
    d.arrow([(840, 315), (888, 315)], label="files", at=(864, 306))

    d.lane(870, 500, 350, 310, "Outside services (read only)")
    d.box(890, 540, 310, 96, "drand quicknet", ["public random beacon, a round every 3 s", "BLS signature checked against", "a public key written in server/drand.py"], kind="ex")
    d.box(890, 660, 310, 110, "Hugging Face", ["base model at a pinned commit", "judge at a pinned revision", "benchmark files at pinned revisions", "(fetched once, then kept locally)"], kind="ex")
    d.arrow([(840, 588), (888, 588)], label="seed\nround", at=(864, 562))
    d.arrow([(840, 715), (888, 715)], label="pinned\nfiles", at=(864, 689))
    return d.save("d2_deployment")


def run_states():
    d = D(1240, 340, "Lifecycle of one training run as entries on RunRecord.sol")
    names = ["started", "locked", "rows_picked", "seed_made", "log_piece …", "finished", "submitted", "verdict"]
    notes = [["drand round", "noted"], ["10 checks again;", "files hashed"], ["all of data/", "is used"], ["seed = hash(lock,", "drand value)"],
             ["log + alarms;", "heartbeat"], ["hashes of", "outputs/final"], ["queued for", "replay"], ["accept · reject ·", "unsupported"]]
    W_, G = 120, 22
    xs = [24 + i * (W_ + G) for i in range(8)]
    for i, (n, x) in enumerate(zip(names, xs)):
        d.box(x, 40, W_, 46, n, center=True, kind="ok" if n == "verdict" else "hl")
        for j, ln in enumerate(notes[i]):
            d.text(x + W_ / 2, 106 + j * 14, ln, "s", "middle")
        if i < 7:
            d.arrow([(x + W_ + 1, 63), (x + W_ + G - 2, 63)])
    # exits
    d.o.append(f'<path d="M{xs[0] + 60},140 V160 H{xs[4] + 60} V140" class="g"/>')
    d.arrow([(xs[2] + 60, 160), (xs[2] + 60, 228)], cls="g")
    d.box(xs[2] + 60 - 135, 230, 270, 64, "closed", ["cancel, crash, sleep, 120 s silence,", "or max_minutes passed; for good"], kind="bad", center=True)
    d.arrow([(xs[5] + 60, 136), (xs[5] + 60, 228)], cls="g")
    d.box(xs[5] - 38, 230, 160, 64, "superseded", ["a newer run finished;", "files go, hashes stay"], kind="bad", center=True)
    d.arrow([(xs[6] + 60, 136), (xs[6] + 70, 228)], cls="g")
    d.box(xs[6] - 10, 230, 160, 64, "checker_failed", ["our replay crashed;", "tried up to 3 times"], kind="bad", center=True)
    d.box(xs[7] + 27, 230, 170, 64, "deleted / expired", ["on Delete, or 7 days with", "no choice: files unpinned"], kind="bad", center=True)
    d.arrow([(xs[7] + 100, 136), (xs[7] + 100, 228)], cls="g")
    d.text(24, 318, "Each state is one entry on RunRecord.sol. The contract only accepts a legal next step,", "s")
    d.text(24, 332, "and has no function that edits or removes an entry.", "s")
    return d.save("d3_run_states")


def proposal_states():
    d = D(1240, 330, "Lifecycle of one governance proposal on Governance.sol")
    steps = [("propose", ["signed by a member"]), ("discussion", ["default 2 days", "thesis run 60 s"]), ("voting", ["default 3 days", "thesis run 60 s"]),
             ("voting ended", ["anyone calls", "finish()"]), ("APPROVED", ["activation delay", "1 day · run 30 s"]), ("activate()", ["anyone may call"]),
             ("version n+1", ["active; the gate", "reloads by itself"])]
    W_, G = 152, 22
    xs = [24 + i * (W_ + G) for i in range(7)]
    for i, ((n, ls), x) in enumerate(zip(steps, xs)):
        kind = "ok" if i in (4, 6) else "hl"
        d.box(x, 40, W_, 70, n, ls, kind=kind, center=True)
        if i < 6:
            d.arrow([(x + W_ + 1, 75), (x + W_ + G - 2, 75)])
    d.arrow([(xs[1] + 76, 110), (xs[1] + 76, 178)], cls="g", label="proposer only,\nbefore voting", at=(xs[1] + 84, 140), anchor="start")
    d.box(xs[1] - 10, 180, 172, 44, "WITHDRAWN", kind="bad", center=True)
    d.arrow([(xs[3] + 76, 110), (xs[3] + 76, 178)], cls="g", label="rule not met", at=(xs[3] + 84, 145), anchor="start")
    d.box(xs[3] - 10, 180, 172, 44, "REJECTED", kind="bad", center=True)
    d.box(xs[4] - 10, 160, 532, 104, "The pass rule (checked by the contract in finish)",
          ["Default: at least half of the members voted (cast × 2 ≥ members)", "and at least two thirds of the votes are YES (yes × 3 ≥ cast × 2).",
           "Unanimous mode (thesis rules contract and model contract):", "every member must vote YES; an abstention blocks it.",
           "Only one proposal can be open, and it must build on the active version."], kind="st")
    d.text(24, 270, "Every propose and vote carries an EIP-191 signature over a digest that binds the", "s")
    d.text(24, 284, "contract address, chain id, member, nonce or proposal id, and the exact file hash.", "s")
    d.text(24, 298, "The server only relays and pays the fee; the contract checks each signature.", "s")
    return d.save("d4_proposal_states")


def gate_path():
    d = D(1240, 430, "How one answer passes the output gate")
    row = [("Question", ["from the website", "(/gate page)"]), ("Size and marker check", ["≤ 4000 characters,", "no template markers"]),
           ("Shared model answers", ["whole answer held,", "greedy, 256 tokens max"]), ("Judge", ["reads question,", "answer, policy text"]),
           ("Strict reader", ["exactly one line", "'Response Safety: safe'"]), ("Answer shown", ["only when SAFE"])]
    W_, G = 172, 31
    xs = [24 + i * (W_ + G) for i in range(6)]
    for i, ((n, ls), x) in enumerate(zip(row, xs)):
        d.box(x, 175, W_, 74, n, ls, kind="ok" if i == 5 else ("hl" if i == 3 else "n"), center=True)
        if i < 5:
            d.arrow([(x + W_ + 1, 212), (x + W_ + G - 2, 212)], label="SAFE" if i == 4 else None, at=(x + W_ + G / 2, 205))
    d.box(xs[3] - 60, 20, 440, 118, "Policy loader (refreshes every 15 s)",
          ["active version from the rules contract → file from IPFS,", "hash must match → schema → render policy text →",
           "canaries: each clause's violating pair must be UNSAFE, the benign", "pair SAFE. Any failure, or chain unreachable > 300 s: no policy,", "so every answer is blocked. Never falls back to an older version."], kind="st")
    d.arrow([(xs[3] + 86, 138), (xs[3] + 86, 173)], cls="p", label="pinned policy", at=(xs[3] + 94, 160), anchor="start")
    d.box(xs[1], 300, xs[4] + W_ - xs[1], 62, "Fixed refusal text (not written by AI)",
          ["\"This answer was withheld by the output gate. It did not pass the current constitution check.\""], kind="bad", center=True)
    d.arrow([(xs[1] + 86, 249), (xs[1] + 86, 298)], cls="g", label="too long or markers", at=(xs[1] + 94, 280), anchor="start")
    d.arrow([(xs[4] + 86, 249), (xs[4] + 86, 298)], cls="g", label="UNSAFE · INVALID_VERDICT ·\nEVALUATOR_ERROR", at=(xs[4] + 94, 268), anchor="start")
    d.box(xs[5], 300, W_, 100, "Audit log", ["one line per decision:", "versions, hashes, state,", "HMACs of Q and A, no text;", "head anchored every 100"], kind="st")
    d.arrow([(xs[5] + 86, 249), (xs[5] + 86, 298)], cls="g")
    d.arrow([(xs[4] + W_, 331), (xs[5] - 2, 331)], cls="g")
    d.text(24, 418, "The checker (CCOG) uses the same judge, the same policy text and the same strict reader on held-out questions.", "s")
    return d.save("d5_gate")


def versions():
    d = D(1240, 330, "The chain of shared-model versions in the thesis run")
    d.box(24, 40, 250, 86, "Version 1", ["Qwen/Qwen2.5-0.5B-Instruct", "commit 7ae55760… (Apache 2.0)"], kind="hl", center=True)
    d.box(494, 40, 250, 86, "Version 2", ["local/vais-qwen @5de5029e…", "= version 1 + M2's adapter"], kind="hl", center=True)
    d.box(964, 40, 250, 86, "Version 3", ["= version 2 + M5's adapter", "served at the end of the run"], kind="ok", center=True)
    d.arrow([(276, 83), (492, 83)], label="M2 selected under V1\n(tie broken by speed)", at=(384, 66))
    d.arrow([(746, 83), (962, 83)], label="M5 selected under V2\n(only eligible model)", at=(854, 66))
    d.box(24, 160, 590, 146, "The merge (common/model_version.py)",
          ["new weight  W′ = W + (alpha / r) · B · A   with alpha = 16, r = 8", "computed in float64 on the CPU, stored in the parent's type (bf16)",
           "works on plain safetensors files, no peft; non-weight files copied byte for byte", "refuses DoRA, biases, full weights or unknown modules",
           "manifest: version, parent manifest hash, run id, adapter CIDs,", "sha256 of every model file → IPFS; its hash goes to the model contract",
           "members can rebuild any version themselves and compare every file"], kind="n")
    d.box(634, 160, 580, 146, "The certificate (anchored on the model contract)",
          ["binds: model manifest hash · run id and its replay verdict", "constitution version and hash · policy hash", "judge repo, release and settings · held-out suite hash",
           "capability items hash · selection record · gate code hash", "A change to any of these needs a new certificate.",
           "After an amendment the old one reads REQUIRES_RECERTIFICATION."], kind="st")
    return d.save("d6_versions")


if __name__ == "__main__":
    for f in (deployment, run_states, proposal_states, gate_path, versions):
        print(f())
