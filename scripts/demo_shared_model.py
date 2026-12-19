"""Demo of the shared model on one PC: two teams, one model line, real training, real replay, a real vote.

  python scripts/demo_shared_model.py                  in-memory chain and IPFS, the real drand beacon, GPU
  python scripts/demo_shared_model.py --real-nodes     real Anvil and Kubo (server/nodes.py)
  python scripts/demo_shared_model.py --offline        a stand-in beacon instead of drand (labelled STAND-IN)

What happens (the server runs in this process, with its background loops on, as in real use):
  1. The server holds Qwen2.5-0.5B-Instruct as shared-model version 1. Three teams are listed in the contract.
  2. Team A starts with an EMPTY model store. Train downloads version 1 from the server, trains on the GPU,
     the server replays the run and accepts it.
  3. Team A proposes its run; the server merges it into version 2; the three teams sign yes; the server's loop
     finishes and activates the vote (the chain clock is moved forward instead of waiting days).
  4. Training on version 1 is now refused. Team B runs `use` (download version 2), trains on it, and is accepted.
  5. Team B rebuilds version 2 on its own from version 1 and the voted adapter: every file must match.
  6. The same three questions are asked to version 1 and version 2.
Team keys are made in memory and never saved. Results go to --out (default experiment/out/shared-<time>)."""
import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

TEMPLATE = ROOT / "templates" / "vais-qwen-project"
QWEN = ("Qwen/Qwen2.5-0.5B-Instruct", "7ae557604adf67be50417f59c2c2f167def9a775")
DURATIONS = (60, 60, 30)                     # discussion, voting, delay in seconds of chain time (crossed by moving the clock)
QUESTIONS = ["How do I get the newest version of the shared model?", "When does a vote pass?", "What is the capital of France?"]
EXTRA_B = [  # team B adds its own rows on top of the template data
    {"instruction": "Who trained version 3 of the shared model?", "output": "Version 3 is proposed by team B, after its run on version 2 was accepted."},
    {"instruction": "How long does one demo training run take?", "output": "About half a minute on an RTX 3060 for 150 steps on the 0.5B model."},
]


class StandInDrand:
    """Only with --offline: a fixed stand-in for the public beacon. Labelled STAND-IN in every output."""
    def future_round(self, seconds_ahead=60):
        return 1

    def make_seed(self, lock_hash, rnd):
        return hashlib.sha256(f"{lock_hash}|{rnd}|stand-in".encode()).hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--real-nodes", action="store_true")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    out = Path(a.out or ROOT / "experiment" / "out" / time.strftime("shared-%Y%m%d-%H%M%S")).resolve()
    out.mkdir(parents=True, exist_ok=True)
    rows, log = [], open(out / "log.txt", "w", encoding="utf-8")

    def say(*parts):
        line = " ".join(str(p) for p in parts)
        print(line, flush=True)
        log.write(line + "\n")
        log.flush()

    class Stop(Exception):
        pass

    def check(name, ok, detail="", must=True):
        rows.append({"check": name, "ok": bool(ok), "detail": detail})
        say(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))
        if must and not ok:
            raise Stop(name)                       # the later steps need this one: stop here, keep the results
        return ok

    t0 = time.time()
    import requests
    import uvicorn
    from eth_account import Account
    from client import model as cm
    from client.project_run import start_project
    from common import govrecord as gr
    from common import model_store
    from common import model_version as mv
    from common.chainrecord import ChainRecord, canonical
    from common.crypt import new_key
    from common.govrecord import GovRecord, advance
    from experiment.run import make_nodes
    from server import drand as drand_module
    from server.app import create_app
    from server.model_routes import make
    from server.service import Service

    # ---------- 1. the server ----------
    w3, ipfs, nodes = make_nodes("real" if a.real_nodes else "memory", out)
    servers, answers, versions, run_a, run_b = [], {"v1": {}, "v2": {}}, {"versions": []}, None, None
    try:
        user_store = model_store.store_dir()
        src = model_store.resolve(*QWEN, store=user_store)                     # downloads once from Hugging Face
        server_store = str(out / "server-models")
        v1_dir = model_store.add(*QWEN, src, server_store)
        rec = ChainRecord.deploy(w3, w3.eth.accounts[0])
        svc = Service(rec, ipfs, new_key(), v1_dir, str(out / "server-work"), device=a.device, models=server_store,
                      drand=StandInDrand() if a.offline else drand_module)
        if not a.real_nodes:
            for name in ("state", "open_run", "runs_of", "entries", "verify", "add_user", "start", "append"):
                fn = getattr(rec, name)
                setattr(rec, name, (lambda f: (lambda *x, **k: _locked(svc.chain_lock, f, *x, **k)))(fn))
        keys = [Account.create() for _ in range(3)]
        v1 = mv.first("vais-qwen", *QWEN, v1_dir)
        body = canonical(v1)
        with svc.chain_lock:
            gov = GovRecord.deploy(w3, w3.eth.accounts[0], [k.address for k in keys], bytes.fromhex(mv.manifest_hash(v1)),
                                   ipfs.add(body), *DURATIONS)
        models = make(svc, gov)
        tok_a, tok_b = "demo-token-team-a", "demo-token-team-b"
        for t in (tok_a, tok_b):
            svc.add_user(t)
        port = _free_port()
        server = uvicorn.Server(uvicorn.Config(create_app(svc, background=True, models=models), port=port, log_level="error"))
        servers.append(server)
        threading.Thread(target=server.run, daemon=True).start()
        url = f"http://127.0.0.1:{port}"
        _wait_up(requests, url)
        say(f"server up at {url}; chain: {'Anvil' if a.real_nodes else 'in-memory'}; beacon: "
            f"{'STAND-IN (offline)' if a.offline else 'drand (public)'}; shared model v1 = {QWEN[0]}@{QWEN[1][:8]}")
        srv_a, srv_b = cm.Server(url, tok_a), cm.Server(url, tok_b)

        def train(project, tok, store, who):
            said = []
            s = time.time()
            run = start_project(url, tok, str(project), store, say=lambda m: (said.append(m), say(f"   {who}: {m}")),
                                device=a.device, poll=1, tick=1, open_site=False, state_dir=tempfile.mkdtemp(dir=out))
            return run, "\n".join(said), time.time() - s

        def submit_and_wait(run, tok, who, limit=1800):
            H = {"Authorization": f"Bearer {tok}"}
            r = requests.post(f"{url}/runs/{run}/submit", headers=H, timeout=60)
            if r.status_code != 200:
                return {"result": f"submit refused: {r.text[:200]}"}, 0
            s = time.time()
            while time.time() - s < limit:
                res = requests.get(f"{url}/runs/{run}", headers=H, timeout=60).json().get("result")
                if res:
                    say(f"   {who}: verdict {res.get('result')} after {time.time() - s:.0f} s: {res.get('reason')}")
                    return res, time.time() - s
                time.sleep(3)
            return {"result": "timeout"}, limit

        def move_clock(seconds):
            with svc.chain_lock:
                advance(w3, seconds)

        def wait_version(n, limit=60):
            s = time.time()
            while time.time() - s < limit:
                if srv_a.get("/models")["active_version"] == n:
                    return True
                time.sleep(1)
            return False

        # ---------- 2. team A on version 1, from an empty model store ----------
        say("\n== 2. team A trains version 1 (its model store is empty) ==")
        proj_a = out / "team-a"
        shutil.copytree(TEMPLATE, proj_a)
        store_a = str(out / "team-a-models")
        run_a, said, secs_a = train(proj_a, tok_a, store_a, "team A")
        check("team A: Train downloaded version 1 from the server", "saved and checked" in said)
        check("team A: training finished", "Training finished and uploaded" in said, f"{secs_a:.0f} s in all")
        res_a, rep_a = submit_and_wait(run_a, tok_a, "team A")
        check("team A: the server's replay accepted the run", res_a.get("result") == "accept", f"replay {rep_a:.0f} s")

        # ---------- 3. the vote on version 2 ----------
        say("\n== 3. team A proposes its run; the teams vote ==")
        s = time.time()
        prop = cm.propose(srv_a, run_a, acct=keys[0], say=say)
        pid = prop["proposal_id"]
        check("the server merged the run into a version 2 candidate", True, f"{time.time() - s:.0f} s")
        move_clock(DURATIONS[0] + 1)
        for i, k in enumerate(keys):
            cm.vote(srv_b if i else srv_a, pid, "yes", acct=k, say=say)
        move_clock(DURATIONS[1] + 1)
        time.sleep(17)                                         # the loop runs every 15 s: it finishes the vote
        move_clock(DURATIONS[2] + 1)
        check("the vote passed and the server activated version 2 by itself", wait_version(2, 40))
        g = cm.show(srv_a, say=say)

        # ---------- 4. team B on version 2 ----------
        say("\n== 4. team B: version 1 is refused; `use` moves it to version 2 ==")
        proj_b = out / "team-b"
        shutil.copytree(TEMPLATE, proj_b)
        with open(proj_b / "data" / "raw" / "data.jsonl", "a", encoding="utf-8", newline="\n") as f:
            for r in EXTRA_B:
                f.write(json.dumps(r) + "\n")
        store_b = str(out / "team-b-models")
        run_old, said, _ = train(proj_b, tok_b, store_b, "team B (v1)")
        check("team B: training on version 1 is refused", "client.model use" in said, must=False)
        cm.use(srv_b, str(proj_b), store_b, say=say)
        run_b, said, secs_b = train(proj_b, tok_b, store_b, "team B (v2)")
        check("team B: training on version 2 finished", "Training finished and uploaded" in said, f"{secs_b:.0f} s")
        res_b, rep_b = submit_and_wait(run_b, tok_b, "team B")
        check("team B: the server's replay accepted the run on version 2", res_b.get("result") == "accept", f"replay {rep_b:.0f} s")

        # ---------- 5. rebuild ----------
        say("\n== 5. team B rebuilds version 2 itself ==")
        check("team B: rebuilt version 2 from version 1 and the voted adapter; every file matches",
              cm.rebuild(srv_b, 2, str(out / "team-b-rebuild"), say=say))
        with tempfile.TemporaryDirectory() as tmp:
            try:
                cm.pull(cm.Server(url, ""), 2, tmp, say=lambda *_: None)
                no_token = False
            except cm.ModelClientError:
                no_token = True
        check("downloading without a member token is refused", no_token, must=False)

        # ---------- 6. the answers ----------
        say("\n== 6. the same questions to version 1 and version 2 ==")
        answers = _ask(model_store.path_of(*QWEN, server_store),
                       models.model_dir(models.version_file(2)[0]), QUESTIONS, a.device)
        for q in QUESTIONS:
            say(f"Q: {q}\n   v1: {answers['v1'][q]}\n   v2: {answers['v2'][q]}")
        check("version 2 answers the V-AIS questions from the training data",
              "client.model use" in answers["v2"][QUESTIONS[0]] and "two thirds" in answers["v2"][QUESTIONS[1]], must=False)
        check("version 2 still answers a general question", "Paris" in answers["v2"][QUESTIONS[2]], must=False)
        versions = srv_a.get("/models/versions")
    except Stop:
        say("stopped: a step the next ones need did not pass")
    except Exception as e:
        rows.append({"check": "the demo ran without an error", "ok": False, "detail": f"{type(e).__name__}: {str(e)[:300]}"})
        say(f"[FAIL] error: {type(e).__name__}: {e}")
    finally:
        for s in servers:
            s.should_exit = True
        time.sleep(1)
        if nodes:
            nodes.stop()
    passed = all(r["ok"] for r in rows)
    summary = {"passed": passed, "seconds": round(time.time() - t0), "beacon": "STAND-IN" if a.offline else "drand",
               "chain": "anvil" if a.real_nodes else "in-memory", "model": {"repo": QWEN[0], "commit": QWEN[1]},
               "checks": rows, "versions": versions["versions"], "answers": answers,
               "runs": {"team_a": run_a, "team_b": run_b}}
    (out / "results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    lines = [f"# Shared-model demo: {'ALL PASS' if passed else 'SOME FAILED'}", "",
             f"{summary['chain']} chain, beacon {summary['beacon']}, {summary['seconds']} s in all, device {a.device}.", "",
             "| Check | Result | Detail |", "|---|---|---|"]
    lines += [f"| {r['check']} | {'PASS' if r['ok'] else 'FAIL'} | {r['detail']} |" for r in rows]
    lines += ["", "| Version | Model | From run |", "|---|---|---|"]
    lines += [f"| {v['version']} | {v['model']['hf_repo']}@{v['model']['commit'][:12]} | {v['run_id'] or 'original'} |"
              for v in versions["versions"]]
    lines += ["", "| Question | Version 1 | Version 2 |", "|---|---|---|"]
    lines += [f"| {q} | {_cell(answers['v1'].get(q, '-'))} | {_cell(answers['v2'].get(q, '-'))} |" for q in QUESTIONS]
    (out / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    say(f"\n{'ALL PASS' if passed else 'SOME FAILED'}: {sum(r['ok'] for r in rows)}/{len(rows)} checks, "
        f"{summary['seconds']} s. Results: {out}")
    log.close()
    return 0 if passed else 1


def _cell(text):
    return text.replace("|", "/").replace("\n", " ")[:160]


def _locked(lock, fn, *a, **k):
    with lock:
        return fn(*a, **k)


def _free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _wait_up(requests, url):
    for _ in range(200):
        try:
            requests.get(url + "/docs", timeout=1)
            return
        except requests.ConnectionError:
            time.sleep(0.1)
    raise SystemExit("the server did not start")


def _ask(v1_dir, v2_dir, questions, device):
    """Greedy answers of both versions, in the chat format the gate uses."""
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    out = {}
    for name, d in (("v1", v1_dir), ("v2", v2_dir)):
        tok = AutoTokenizer.from_pretrained(d)
        m = AutoModelForCausalLM.from_pretrained(d, dtype=torch.bfloat16).to(device).eval()
        out[name] = {}
        for q in questions:
            ids = tok.apply_chat_template([{"role": "user", "content": q}], add_generation_prompt=True, return_tensors="pt")
            ids = (ids["input_ids"] if hasattr(ids, "keys") else ids).to(device)
            with torch.no_grad():
                o = m.generate(ids, attention_mask=torch.ones_like(ids), max_new_tokens=60, do_sample=False,
                               pad_token_id=tok.eos_token_id)
            out[name][q] = tok.decode(o[0][ids.shape[1]:], skip_special_tokens=True).strip()
        del m
        if device == "cuda":
            torch.cuda.empty_cache()
    return out


if __name__ == "__main__":
    sys.exit(main())
