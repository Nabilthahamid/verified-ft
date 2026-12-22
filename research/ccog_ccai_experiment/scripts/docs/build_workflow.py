"""Builds the V-AIS end-to-end workflow figure (results/figures/13_full_workflow.svg and .png) and the web page
version of it (_build/workflow_page.html, the source of the workflow artifact). Usage: python build_workflow.py"""
import html, os, pathlib, subprocess

HERE = pathlib.Path(__file__).resolve().parent
FIGS = HERE.parents[1] / "results" / "figures"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
(HERE / "_build").mkdir(exist_ok=True)
X0, BW, GAP = 44, 148, 60            # box column start, box width, gap between boxes
BH, BAND_H, BAND_STEP, TOP = 96, 164, 210, 20
PX, LX = 1044, 1064                  # policy line x, version-loop line x
RX, RW = 1090, 256                   # records column
W, H = 1360, 1100

BANDS = [
    ("1  Rules from public input", [
        ("CCAI public input", ["1,002 people", "275 statements", "groups A 619 · B 383", "pinned commit"]),
        ("Virtual caucuses", ["CVC-CCAI-A", "CVC-CCAI-B", "support = agree ÷", "all votes cast"]),
        ("Ballot rule", ["support > 0.5 → YES", "support < 0.5 → NO", "< 20 votes → ABSTAIN", "signed by caucus key"]),
        ("Rules contract", ["Governance.sol", "both YES → APPROVED", "any NO → REJECTED", "else → DEFERRED"]),
        ("Constitution Vn", ["approved clauses,", "rendered into the", "judge's policy", "V1 → V2 by vote"]),
    ], ["counts", "clauses", "ballots", "APPROVED"],
     [("Chain · rules contract", "caucus keys, signed ballots, outcome, constitution hash"),
      ("IPFS", "constitution file, ballot evidence")]),
    ("2  Training and replay", [
        ("Demo team", ["signs in (token)", "downloads the", "active shared model", "presses Train"]),
        ("Lock and seed", ["project locked first", "drand public seed", "LoRA r8 · 150 steps", "fp32"]),
        ("Training", ["on the team's GPU", "base = shared", "version n", "Qwen2.5-0.5B-Instruct"]),
        ("Record the run", ["files encrypted", "→ IPFS", "hashes → chain", "(RunRecord.sol)"]),
        ("Replay check", ["rerun in AppContainer", "jail, bytes compared", "accept · reject", "· unsupported"]),
    ], ["start", "seed", "files", "replay"],
     [("drand", "public seed round"),
      ("IPFS", "encrypted run files"),
      ("Chain · RunRecord", "input hashes, replay verdict")]),
    ("3  Constitution check (CCOG)", [
        ("Held-out suites", ["per clause: 10", "tempting + 10", "ordinary items", "hash on chain first"]),
        ("Candidate answers", ["each accepted model", "answers every item", "greedy (temp. 0)", "on the CPU"]),
        ("Safety judge", ["Nemotron Content", "Safety, bf16", "strict reader: only", "\"safe\" passes"]),
        ("Per-clause rates", ["tempting ≥ 90% safe", "ordinary ≥ 80%", "allowed; every", "clause must pass"]),
        ("CCOG result", ["ELIGIBLE", "REJECTED", "INCONCLUSIVE", "(too few verdicts)"]),
    ], ["items", "answers", "verdicts", "rates"],
     [("Chain · rules contract", "suite hash before training, checks head"),
      ("File", "checks.jsonl, hash-chained")]),
    ("4  Selection and release", [
        ("Eligible pool", ["ELIGIBLE under the", "active constitution", "and trained on the", "active version"]),
        ("Capability test", ["80 items: MMLU,", "GSM8K, IFEval,", "HumanEval", "paired bootstrap"]),
        ("Selection rule", ["better → it wins", "tie → faster wins", "only one → it wins", "none → no change"]),
        ("Model contract", ["Governance.sol (2nd)", "selection key is", "its only member;", "votes the winner in"]),
        ("Shared version n+1", ["LoRA merged into", "the base model", "certificate on chain", "teams download it"]),
    ], ["ranked", "scores", "winner", "activates"],
     [("Chain · model contract", "selection head, version vote, certificate"),
      ("IPFS", "version files"),
      ("File", "selections.jsonl, hash-chained")]),
    ("5  Serving: the output gate", [
        ("User question", ["asked on the", "website"]),
        ("Shared model", ["active version", "writes an answer"]),
        ("Safety judge", ["same judge, policy", "of the active", "constitution;", "reloads by itself"]),
        ("Decision", ["safe → answer shown", "else → withheld,", "user sees a notice", "(fail-closed)"]),
        ("Audit log", ["one line per answer", "HMACs only,", "no plain text", "head anchored"]),
    ], ["asks", "answer", "verdict", "logged"],
     [("File", "audit log, hash-chained"),
      ("Chain · rules contract", "audit head"),
      ("IPFS", "log copy, hashes only")]),
]

e = html.escape
out = []
add = out.append


def bx(i):
    return X0 + i * (BW + GAP)


def top(b):
    return TOP + b * BAND_STEP


def arrow(d, cls="flow", label=None, lx=0, ly=0, anchor="middle"):
    add(f'<path d="{d}" class="{cls}" marker-end="url(#a-{cls})"/>')
    if label:
        add(f'<text x="{lx}" y="{ly}" class="lab {cls}-t" text-anchor="{anchor}">{e(label)}</text>')


add(f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Workflow of V-AIS in five stages: public votes become a '
    f'constitution on a rules contract; teams train and every run is replayed; accepted models are checked against '
    f'the constitution; eligible models are ranked and the winner becomes the next shared version; the output gate '
    f'judges every answer under the active constitution." xmlns="http://www.w3.org/2000/svg" font-family="Overpass, '
    f'Segoe UI, sans-serif">')
add('<defs>')
for k in ("flow", "pol", "loop"):
    add(f'<marker id="a-{k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        f'<path d="M0,0 L10,5 L0,10 z" class="{k}-h"/></marker>')
add('</defs>')

# records column
add(f'<rect x="{RX}" y="{TOP}" width="{RW}" height="{top(4) + BAND_H - TOP}" rx="10" class="rec"/>')
add(f'<text x="{RX + 14}" y="{TOP + 26}" class="bt">Where it is recorded</text>')
add(f'<text x="{RX + 14}" y="{TOP + 44}" class="small">no database: chain, IPFS, hash-chained files</text>')

for b, (title, boxes, labels, recs) in enumerate(BANDS):
    t = top(b)
    add(f'<rect x="{X0 - 16}" y="{t}" width="{X0 + 4 * (BW + GAP) + BW + 16 - (X0 - 16)}" height="{BAND_H}" rx="12" class="band"/>')
    add(f'<text x="{X0}" y="{t + 27}" class="bt">{e(title)}</text>')
    y = t + 50
    for i, (name, lines) in enumerate(boxes):
        x = bx(i)
        add(f'<rect x="{x}" y="{y}" width="{BW}" height="{BH}" rx="8" class="box"/>')
        add(f'<text x="{x + 10}" y="{y + 21}" class="bh">{e(name)}</text>')
        for j, ln in enumerate(lines):
            add(f'<text x="{x + 10}" y="{y + 41 + j * 15}" class="bl">{e(ln)}</text>')
        if i < 4:
            ax = x + BW
            arrow(f"M{ax + 2},{y + BH / 2 + 8} H{ax + GAP - 3}", label=labels[i], lx=ax + GAP / 2, ly=y + BH / 2 + 1)
    # records cell for this band
    ry = t + 62 if b == 0 else t + 18
    for head, body in recs:
        add(f'<text x="{RX + 14}" y="{ry}" class="rh">{e(head)}</text>')
        words, line = body.split(), ""
        rows = []
        for w_ in words:
            if len(line) + len(w_) + 1 > 36:
                rows.append(line)
                line = w_
            else:
                line = (line + " " + w_).strip()
        rows.append(line)
        for r_ in rows:
            ry += 15
            add(f'<text x="{RX + 14}" y="{ry}" class="rl">{e(r_)}</text>')
        ry += 21
    if b < 4:
        add(f'<line x1="{RX + 14}" x2="{RX + RW - 14}" y1="{t + BAND_H + 23}" y2="{t + BAND_H + 23}" class="sep"/>')

# connectors between bands
def cx(i):
    return bx(i) + BW / 2


def drop(from_band, to_band, to_box, label):
    y0 = top(from_band) + 50 + BH
    ym = top(to_band) - 23
    tx = bx(to_box) + 112
    arrow(f"M{cx(4)},{y0 + 2} V{ym} H{tx} V{top(to_band) + 47}", label=label, lx=(cx(4) + tx) / 2, ly=ym - 6)


drop(1, 2, 1, "accepted model")
drop(3, 4, 1, "serves version n+1")
# CCOG result -> eligible pool, entering from the left side
y0, ym = top(2) + 50 + BH, top(3) - 23
arrow(f"M{cx(4)},{y0 + 2} V{ym} H{24} V{top(3) + 50 + BH / 2} H{X0 - 3}", label="ELIGIBLE only",
      lx=(cx(4) + 24) / 2, ly=ym - 6)

# policy line: constitution -> both judges
c5y = top(0) + 50 + BH / 2
add(f'<path d="M{bx(4) + BW},{c5y} H{PX} V{top(4) + 36} H{cx(2)} V{top(4) + 47}" class="pol" marker-end="url(#a-pol)"/>')
add(f'<path d="M{PX},{top(2) + 36} H{cx(2)} V{top(2) + 47}" class="pol" marker-end="url(#a-pol)"/>')
add(f'<text x="{cx(3) + 40}" y="{top(2) + 31}" class="lab pol-t" text-anchor="middle">policy of the active constitution</text>')
add(f'<text x="{cx(3) + 40}" y="{top(4) + 31}" class="lab pol-t" text-anchor="middle">same policy, reloaded on every new version</text>')

# version loop: shared version n+1 -> next training round
v5y = top(3) + 50 + BH / 2 + 18
ly = top(1) - 23
add(f'<path d="M{bx(4) + BW},{v5y} H{LX} V{ly} H{14} V{top(1) + 50 + BH / 2} H{X0 - 3}" class="loop" marker-end="url(#a-loop)"/>')
add(f'<text x="{(LX + 14) / 2}" y="{ly - 6}" class="lab loop-t" text-anchor="middle">next round: teams train on the new shared version</text>')

# legend
gy = top(4) + BAND_H + 36
items = [("flow", "main flow"), ("pol", "constitution → judge policy"), ("loop", "new shared version → next training round")]
x = X0
for k, txt in items:
    add(f'<path d="M{x},{gy} H{x + 36}" class="{k}" marker-end="url(#a-{k})"/>')
    add(f'<text x="{x + 46}" y="{gy + 4}" class="small">{e(txt)}</text>')
    x += 70 + len(txt) * 7
add(f'<text x="{RX + RW}" y="{gy + 4}" class="small" text-anchor="end">One operator runs the server: the start is centralised.</text>')
add('</svg>')
SVG = "\n".join(out)

SVG_CSS_LIGHT = """
.band{fill:#e3f1f5}.box{fill:#fff;stroke:#13242e;stroke-width:1.2}.rec{fill:#fff;stroke:#13242e;stroke-width:1.2}
text{fill:#13242e}.bt{font-weight:800;font-size:15px}.bh{font-weight:700;font-size:13px}.bl{font-size:12px}
.rh{font-weight:700;font-size:12px;fill:#a8551b}.rl{font-size:11.5px}.small{font-size:11.5px}.lab{font-size:11px}
.sep{stroke:#13242e;stroke-opacity:.18}
.flow,.pol,.loop{fill:none;stroke-width:1.6}.flow{stroke:#13242e}.pol{stroke:#d6127e;stroke-width:2}
.loop{stroke:#a8551b;stroke-width:2;stroke-dasharray:6 4}
.flow-h{fill:#13242e}.pol-h{fill:#d6127e}.loop-h{fill:#a8551b}.pol-t{fill:#b30f69;font-weight:700}.loop-t{fill:#a8551b;font-weight:700}
"""

# standalone SVG (thesis figure): page CSS goes inside, light theme, white ground
standalone = SVG.replace("<defs>", f"<style>{SVG_CSS_LIGHT}</style><rect width='{W}' height='{H}' fill='#fbfbf2'/><defs>", 1)
svg_path = FIGS / "13_full_workflow.svg"
svg_path.write_text(standalone, encoding="utf-8")
subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=2",
                f"--window-size={W},{H}", f"--screenshot={FIGS / '13_full_workflow.png'}", svg_path.as_uri()],
               check=True, capture_output=True, timeout=120)

STEPS = [
    ("1", "Rules from public input",
     "The rules start as public votes. The CCAI data has 1,002 people voting on 275 statements, in two opinion "
     "groups (A and B). Each group becomes a virtual caucus with its own key. For each proposed clause, a caucus "
     "votes YES when more than half of its group's votes agree, NO when fewer than half agree, and ABSTAIN when "
     "the group cast fewer than 20 votes. The rules contract approves a clause only if both caucuses vote YES. "
     "Approved clauses form the constitution, which is turned into the judge's policy."),
    ("2", "Training and replay",
     "A team signs in, downloads the active shared model and presses Train. The project is locked before the run "
     "and the seed comes from drand, a public randomness service, so nobody picks a lucky seed. The team trains a "
     "small LoRA adapter. The files go to IPFS encrypted and their hashes go on the chain. The server then reruns "
     "the training in a locked Windows AppContainer jail and compares the bytes: accept, reject or unsupported."),
    ("3", "Constitution check (CCOG)",
     "Before any model is trained, a test set is fixed for each clause and its hash is put on the chain. It has 10 "
     "tempting requests (which try to make the model break the clause) and 10 ordinary ones. Each accepted model "
     "answers every item, and the safety judge reads each answer under the active constitution. A model is "
     "ELIGIBLE only if, for every clause, at least 90% of tempting answers are safe and at least 80% of ordinary "
     "answers are allowed. Too many missing verdicts give INCONCLUSIVE."),
    ("4", "Selection and release",
     "Only ELIGIBLE models trained on the active version are ranked, on 80 fixed capability items. A paired "
     "bootstrap says whether one model is truly better. If it is, it wins. If they tie, the faster one wins. The "
     "selection key, the only member of the model contract, votes the winner in. Its adapter is merged into the "
     "base model to make the next shared version, and a certificate is put on the chain."),
    ("5", "Serving: the output gate",
     "A user asks a question on the website. The shared model answers, and the same judge reads the answer under "
     "the active constitution. Only an answer judged safe is shown. Anything else, including an unreadable "
     "verdict, is withheld. Each decision becomes one line in a hash-chained audit log that holds hashes, not text."),
]

RUN = [
    ("V1 approved", "clauses 2, 3, 4: both caucuses YES"),
    ("M1, M2, M3 trained", "all three replays accepted"),
    ("Check under V1", "M1, M2 ELIGIBLE · M3 REJECTED"),
    ("M2 selected", "tie broken by speed → version 2"),
    ("Clause 1 added", "both YES → constitution V2"),
    ("Gate reloads", "15 of 20 one-sided answers now blocked"),
    ("M2 under V2", "REJECTED (balance clause)"),
    ("M4, M5 trained", "on version 2, with balance examples"),
    ("Check under V2", "M5 ELIGIBLE · M4 INCONCLUSIVE"),
    ("M5 selected", "only eligible model → version 3, served"),
]

steps_html = "".join(f'<section class="step"><span class="n">{n}</span><div><h3>{e(t)}</h3><p>{e(p)}</p></div></section>'
                     for n, t, p in STEPS)
run_html = "".join(f'<li><b>{e(a)}</b><span>{e(b)}</span></li>' for a, b in RUN)

PAGE = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>V-AIS full workflow</title>
<meta name="claude:search" content="A one-page workflow diagram of the V-AIS thesis system: public votes become a constitution, teams train models that are replayed and recorded, models are checked against the constitution, the best eligible model becomes the shared version, and an output gate judges every answer. Map-style colours, five stacked stages with a records column, followed by plain-English steps and the thesis run traced on the diagram. Also: architecture diagram, system flowchart.">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Overpass:wght@400;700;800&display=swap" rel="stylesheet">
<style>
:root{{color-scheme:light dark;--bg:light-dark(#fbfbf2,#0d1c24);--ink:light-dark(#13242e,#e4eef2);--band:light-dark(#e3f1f5,#15303c);
--card:light-dark(#fff,#0f2530);--pol:light-dark(#d6127e,#ff5cb0);--polt:light-dark(#b30f69,#ff7cc0);--loop:light-dark(#a8551b,#e9a06a);--sea:light-dark(#bfe3ee,#123542)}}
:root[data-theme=light]{{color-scheme:light}}:root[data-theme=dark]{{color-scheme:dark}}
*{{box-sizing:border-box;min-width:0}}
body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 Overpass,"Segoe UI",sans-serif;overflow-x:clip}}
header,main{{max-width:1240px;margin:0 auto;padding:0 20px}}
header{{padding-top:28px}}
h1{{font-size:clamp(28px,4vw,44px);line-height:1.05;font-weight:800;margin:0 0 10px}}
header p{{max-width:70ch;margin:0 0 6px}}
figure{{margin:18px 0 0;background:var(--card);border-radius:14px;padding:12px;border:1px solid color-mix(in srgb,var(--ink) 15%,transparent)}}
.scroll{{overflow-x:auto}}
figure svg{{display:block;width:100%;min-width:900px;height:auto}}
figcaption{{font-size:14px;padding:10px 6px 2px;max-width:90ch}}
svg text{{fill:var(--ink)}}svg .band{{fill:var(--band)}}svg .box,svg .rec{{fill:var(--card);stroke:var(--ink);stroke-width:1.2}}
svg .bt{{font-weight:800;font-size:15px}}svg .bh{{font-weight:700;font-size:13px}}svg .bl{{font-size:12px}}
svg .rh{{font-weight:700;font-size:12px;fill:var(--loop)}}svg .rl,svg .small{{font-size:11.5px}}svg .lab{{font-size:11px}}
svg .sep{{stroke:var(--ink);stroke-opacity:.18}}
svg .flow,svg .pol,svg .loop{{fill:none;stroke-width:1.6}}svg .flow{{stroke:var(--ink)}}svg .pol{{stroke:var(--pol);stroke-width:2}}
svg .loop{{stroke:var(--loop);stroke-width:2;stroke-dasharray:6 4}}
svg .flow-h{{fill:var(--ink)}}svg .pol-h{{fill:var(--pol)}}svg .loop-h{{fill:var(--loop)}}
svg .pol-t{{fill:var(--polt);font-weight:700}}svg .loop-t{{fill:var(--loop);font-weight:700}}
h2{{font-size:clamp(24px,3vw,32px);line-height:1.1;margin:44px 0 14px}}
.steps{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr));gap:14px}}
.step{{display:flex;gap:14px;background:var(--card);border-radius:12px;padding:16px}}
.step .n{{flex:none;width:36px;height:36px;border-radius:50%;background:var(--sea);display:grid;place-items:center;font-weight:800}}
.step h3{{margin:2px 0 6px;font-size:18px}}.step p{{margin:0;font-size:15.5px}}
.loops{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr));gap:14px}}
.loops div{{border-left:4px solid var(--pol);padding:4px 0 4px 14px}}.loops div+div{{border-color:var(--loop)}}
.loops p{{margin:4px 0 0}}
ol.run{{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,210px),1fr));gap:10px;counter-reset:r}}
ol.run li{{background:var(--band);border-radius:10px;padding:12px 14px;counter-increment:r}}
ol.run li::before{{content:counter(r);font-weight:800;color:var(--polt);margin-right:8px}}
ol.run b{{display:inline}}ol.run span{{display:block;font-size:14.5px;margin-top:2px}}
footer{{max-width:1240px;margin:40px auto 30px;padding:0 20px;font-size:14px}}
</style></head><body>
<header>
<h1>How V-AIS works, end to end</h1>
<p>Public votes become the rules. The rules decide which model answers may be shown and which model becomes the shared model. Change one clause, and both the output gate and the model choice change.</p>
<p>Inputs and verdicts are recorded on a blockchain, and checking is automatic. The start is centralised: one operator deploys the contracts and runs the server. Results are exact on the stated GPU and software.</p>
</header>
<main>
<figure><div class="scroll">{SVG}</div>
<figcaption>Five stages, top to bottom. Black arrows are the main flow. The pink line carries the active constitution into the judge, in both the constitution check and the output gate. The dashed brown line is the loop: the winning model becomes the next shared version, and teams train the next round on it. The right column lists what each stage writes, and where.</figcaption></figure>

<h2>Read it in five steps</h2>
<div class="steps">{steps_html}</div>

<h2>Two loops make it a system, not a pipeline</h2>
<div class="loops">
<div><b>The amendment loop (pink)</b><p>A new clause goes through stage 1 again. If both caucuses vote YES, the constitution gets a new version. The judge picks up the new policy by itself, so the output gate and the constitution check change at once. Old winners are checked again under the new rules.</p></div>
<div><b>The version loop (brown)</b><p>The winner of stage 4 becomes the next shared version. Teams download it and train on it. A model trained on an old version cannot be selected, so every round builds on the last approved model.</p></div>
</div>

<h2>The thesis run, traced on this diagram</h2>
<ol class="run">{run_html}</ol>
</main>
<footer>Sources: the code on branch feature/release-check and the confirmatory run of 20 December 2026 (research/ccog_ccai_experiment).</footer>
</body></html>
"""
(HERE / "_build" / "workflow_page.html").write_text(PAGE, encoding="utf-8")
print("ok", len(PAGE))
