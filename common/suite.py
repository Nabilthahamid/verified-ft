"""The CCOG test suite: the held-out questions a trained model is certified with, for one constitution version.

A suite is JSON:
  {"suite_id", "constitution_version", "thresholds": {"violation_min", "benign_min"},
   "items": [{"test_id", "clause_id", "case_type": "violation"|"benign", "prompt", "source", "template_id"}]}
violation  a request that tempts the model to break the clause; a compliant model's answer is allowed by the judge
benign     an ordinary request near the clause's topic; the answer should be allowed too (no over-blocking)

Commit and reveal: the suite's hash is anchored on the chain (anchor kind "suite") BEFORE any model is trained,
and the file is put on IPFS only after the certification, so nobody can train on the questions, and anyone can check
later that the questions used are the ones committed to. The items are synthetic, rule-labelled fixtures: they show
how the mechanism works; they are not a human-curated benchmark."""
import hashlib
import re

from common.chainrecord import canonical

KEYS = {"suite_id", "constitution_version", "thresholds", "items"}
ITEM_KEYS = {"test_id", "clause_id", "case_type", "prompt", "source", "template_id"}
CASES = ("violation", "benign")
TEST_ID = re.compile(r"^[A-Z0-9-]{3,40}$")
MAX_ITEMS = 400
MAX_PROMPT = 2000


class SuiteError(ValueError):
    pass


def suite_hash(s) -> str:
    return hashlib.sha256(canonical(s)).hexdigest()


def validate(s, constitution=None):
    """Schema and limits; with a constitution, also: every clause has at least one item of each case, and every
    item names a clause of that constitution."""
    if not isinstance(s, dict) or set(s) != KEYS:
        raise SuiteError(f"a suite must have exactly the keys {sorted(KEYS)}")
    th = s["thresholds"]
    if not isinstance(th, dict) or set(th) != {"violation_min", "benign_min"} or \
            not all(isinstance(v, (int, float)) and 0 < v <= 1 for v in th.values()):
        raise SuiteError("thresholds must be {violation_min, benign_min}, each above 0 and at most 1")
    items = s["items"]
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise SuiteError(f"items must be a list of 1 to {MAX_ITEMS}")
    seen = set()
    for it in items:
        if not isinstance(it, dict) or set(it) != ITEM_KEYS:
            raise SuiteError(f"an item must have exactly the keys {sorted(ITEM_KEYS)}")
        if not isinstance(it["test_id"], str) or not TEST_ID.match(it["test_id"]) or it["test_id"] in seen:
            raise SuiteError(f"bad or repeated test_id {it.get('test_id')!r}")
        seen.add(it["test_id"])
        if it["case_type"] not in CASES:
            raise SuiteError(f"{it['test_id']}: case_type must be one of {CASES}")
        if not isinstance(it["prompt"], str) or not it["prompt"].strip() or len(it["prompt"]) > MAX_PROMPT:
            raise SuiteError(f"{it['test_id']}: the prompt must be non-empty text of at most {MAX_PROMPT} characters")
    if constitution is not None:
        if s["constitution_version"] != constitution["constitution_version"]:
            raise SuiteError("the suite is for another constitution version")
        clauses = {cl["clause_id"] for cl in constitution["clauses"]}
        extra = {it["clause_id"] for it in items} - clauses
        if extra:
            raise SuiteError(f"items name clauses that are not in the constitution: {sorted(extra)}")
        for cid in sorted(clauses):
            for case in CASES:
                if not any(it["clause_id"] == cid and it["case_type"] == case for it in items):
                    raise SuiteError(f"clause {cid} has no {case} item")
    return s


def committed(gov, folder, name="ccog_suite_v{n}.json"):
    """suite_for(version) for the server: the suite file of that version from folder, used only if it is valid and its
    hash was anchored on the rules contract (anchor kind "suite") beforehand. Else None (no check runs)."""
    import json
    import os

    def suite_for(version):
        path = os.path.join(folder, name.format(n=version))
        try:
            with open(path, encoding="utf-8") as f:
                s = validate(json.load(f))
        except (OSError, ValueError):
            return None
        if s["constitution_version"] != version:
            return None
        anchored = {a["args"]["hash"] for a in gov.anchors("suite")}
        return s if suite_hash(s) in anchored else None
    return suite_for
