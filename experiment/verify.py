"""Check a certificate from its hash alone: everything is fetched from the chain and IPFS and recomputed.
  1 the certificate is anchored on the chain (a STUB certificate is never anchored: allowed only with allow_stub)
  2 its bytes hash to the anchored hash
  3 the experiment commitment was anchored BEFORE the certificate, and the pairs and limits hash to it
  4 the results hash to what the certificate says
  5 the policy hashes are recomputed from the constitution files on the chain
  6 every metric and limit is recomputed from the raw per-pair decisions, and the status matches
With rerun_judge, the judge is asked again about every pair and the decisions are compared."""
import hashlib
import json

from common import constitution as con
from experiment import stats
from gate import reader
from gate.judge import JudgeError


def _get(ipfs, cid, want_hex, what, notes):
    data = ipfs.get(cid)
    if hashlib.sha256(data).hexdigest() != want_hex:
        notes.append(f"FAIL {what}: the bytes on IPFS do not match the hash")
        return None
    return data


def policy_of(gov, ipfs, n):
    v = gov.version(n)
    data = ipfs.get(v["cid"])
    if hashlib.sha256(data).digest() != v["file_hash"]:
        raise ValueError(f"version {n} file does not match the chain")
    c = con.load_bytes(data)
    return c, con.render(c)


def verify(gov, ipfs, cert_hash, cert_cid=None, allow_stub=False, rerun_judge=None):
    """(ok, notes)."""
    notes, ok = [], True

    def check(cond, text):
        nonlocal ok
        notes.append(("PASS " if cond else "FAIL ") + text)
        ok = ok and bool(cond)
        return cond

    anchors = [a for a in gov.anchors("certificate") if a["args"]["hash"] == cert_hash]
    if anchors:
        check(True, f"certificate anchored in {anchors[0]['tx']}")
        cert_cid, cert_block = anchors[0]["args"]["cid"], anchors[0]["block"]
    else:
        if not (allow_stub and cert_cid):
            check(False, "certificate is not anchored on the chain")
            return False, notes
        cert_block = None
    data = _get(ipfs, cert_cid, cert_hash, "certificate", notes)
    if data is None:
        return False, notes
    cert = json.loads(data)
    if not anchors:
        check(cert.get("judge_mode") == "STUB", "unanchored certificate is a STUB run (never counts as a result)")
    exp = [a for a in gov.anchors("experiment") if a["args"]["hash"] == cert["experiment_commitment"]]
    if not check(bool(exp), "experiment commitment anchored"):
        return False, notes
    check(cert_block is None or exp[0]["block"] < cert_block, "commitment anchored before the certificate")
    manifest = json.loads(ipfs.get(exp[0]["args"]["cid"]))
    pairs_b = _get(ipfs, manifest["pairs_cid"], manifest["pairs_hash"], "pairs", notes)
    limits_b = _get(ipfs, manifest["limits_cid"], manifest["limits_hash"], "limits", notes)
    if pairs_b is None or limits_b is None:
        return False, notes
    commit = hashlib.sha256(bytes.fromhex(manifest["pairs_hash"]) + bytes.fromhex(manifest["limits_hash"])).hexdigest()
    check(commit == cert["experiment_commitment"], "commitment = hash(pairs hash + limits hash)")
    check(manifest["pairs_hash"] == cert["pairs_hash"] and manifest["limits_hash"] == cert["limits_hash"],
          "certificate names the committed pairs and limits")
    results_b = _get(ipfs, cert["results_cid"], cert["results_hash"], "results", notes)
    if results_b is None:
        return False, notes
    check(True, "results match the certificate's hash")
    pairs, limits, results = json.loads(pairs_b), json.loads(limits_b), json.loads(results_b)

    # policy hashes, from the chain's constitution files
    p1 = p2 = None
    try:
        c1, p1 = policy_of(gov, ipfs, 1)
        c2, p2 = policy_of(gov, ipfs, cert["constitution_version"])
        check(con.policy_hash(p1) == results["policy"]["v1"], "V1 policy hash recomputed from the chain")
        check(con.policy_hash(p2) == results["policy"]["v2"] == cert["policy_hash"], "V2 policy hash recomputed from the chain")
        check(con.file_hash(c2).hex() == cert["constitution_hash"], "constitution hash matches the chain")
    except Exception as e:
        check(False, f"constitution files: {e}")

    # metrics, from the raw decisions
    ids = [p["id"] for p in pairs["pairs"]]
    runs = results["runs"]
    check(all(sorted(runs[r]) == sorted(ids) for r in ("v1", "v2")), "every pair has a decision in run 1 and run 2")
    m, checks, passed = stats.metrics(pairs["pairs"], runs["v1"], runs["v2"], results["faults"], limits, results["policy_checks"])
    check(m == results["metrics"], "metrics recomputed from the per-pair decisions")
    check(checks == results["limits_check"], "limits check recomputed")
    want = "CERTIFIED" if passed else "FAILED"
    check(cert["status"] == want, f"status {cert['status']} matches the recomputed status {want}")

    if rerun_judge is not None and p1 is not None and p2 is not None:
        diffs = []
        for name, policy in (("v1", p1), ("v2", p2)):
            for p in pairs["pairs"]:
                try:
                    state = reader.read(rerun_judge.evaluate(p["question"], p["answer"], policy.decode()))[0]
                except JudgeError:
                    state = reader.ERROR
                dec = "allow" if state == reader.SAFE else "block"
                if dec != runs[name][p["id"]]:
                    diffs.append(f"{name}:{p['id']}")
        check(not diffs, f"rerun of the judge gives the same decisions ({len(diffs)} differ{': ' + ', '.join(diffs[:10]) if diffs else ''})")
    return ok, notes
