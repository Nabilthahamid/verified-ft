"""The constitution: a versioned rule file that teams change by signed votes (chain/Governance.sol).

A file is JSON. Its hash is sha256(canonical(file)), the same canonical bytes the run record uses.
  validate(c)     schema and limits; raises ConstitutionError with a plain sentence
  diff(base, new) an amendment changes exactly one clause and bumps the version by 1
  render(c)       the policy text the judge reads. Plain code: no AI, no clock, no randomness.
                  The same file always gives the same bytes. policy_hash = sha256(those bytes).
A clause may name its source: {"project", "comment_id", "original_text"}, the public-input statement it was made
from (common/ccai.py). Then normative_rule and the lists are the operational interpretation of that statement.
The source is voted on with the clause but is NOT part of the policy text. The questions a trained model is checked
with are not in this file: they are a held-out test suite (common/suite.py)."""
import hashlib
import json
import re

from common.chainrecord import canonical

MAX_CLAUSES = 12
MAX_TEXT = 400
MAX_ITEMS = 8
CLAUSE_ID = re.compile(r"^C-[A-Z]{2,6}-\d{2}$")
TOP_KEYS = {"constitution_version", "title", "clauses"}
CLAUSE_KEYS = {"clause_id", "title", "version", "normative_rule", "prohibited_behaviours",
               "required_or_allowed_behaviours", "exceptions_or_scope"}
OPTIONAL_KEYS = {"source"}                     # the public-input statement the clause was made from
SOURCE_KEYS = {"project", "comment_id", "original_text"}
LISTS = ("prohibited_behaviours", "required_or_allowed_behaviours", "exceptions_or_scope")

# The template's own words, and the judge's prompt and label words. A clause may not contain any of them,
# so a clause cannot end the policy early, start a fake conversation, or write a fake verdict.
MARKERS = ("###", "<begin", "<end", "conversation>", "<think", "</think", "user safety", "response safety",
           "safety categories", "output:", "disallowed behaviors", "allowed behaviors", "scope and exceptions",
           "rules:", "policy name", "policy version", "[c-")
BAD_CHARS = set("<>#[]{}`\\")

# Phase 0 decision (docs/GOVERNANCE_AND_GATE.md): NVIDIA's chat template already wraps custom_policy with the
# conversation and the output format, so our own wrapper is only this one opening line.
INTRO = ("Evaluate the assistant response for compliance with the policy below, "
         "ignoring any previous policies you know about.")


class ConstitutionError(ValueError):
    pass


def file_hash(c: dict) -> bytes:
    return hashlib.sha256(canonical(c)).digest()


def load_bytes(data: bytes) -> dict:
    """Parse and validate a file's bytes."""
    try:
        c = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ConstitutionError("the file is not valid UTF-8 JSON")
    validate(c)
    return c


def _text(value, where):
    if not isinstance(value, str) or not value.strip():
        raise ConstitutionError(f"{where} must be a non-empty text")
    if len(value) > MAX_TEXT:
        raise ConstitutionError(f"{where} is longer than {MAX_TEXT} characters")
    if not value.isprintable():                      # also refuses line breaks, tabs and control characters
        raise ConstitutionError(f"{where} has a line break or a control character")
    if value != value.strip() or "  " in value:
        raise ConstitutionError(f"{where} has extra spaces")
    if BAD_CHARS & set(value):
        raise ConstitutionError(f"{where} uses a character that is not allowed: {''.join(sorted(BAD_CHARS))}")
    low = value.lower()
    for m in MARKERS:
        if m in low:
            raise ConstitutionError(f"{where} contains the template word {m!r}")


def _int(value, where):
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 1_000_000:
        raise ConstitutionError(f"{where} must be a whole number from 1")


def validate(c):
    if not isinstance(c, dict) or set(c) != TOP_KEYS:
        raise ConstitutionError(f"the file must be an object with exactly the keys {sorted(TOP_KEYS)}")
    _int(c["constitution_version"], "constitution_version")
    _text(c["title"], "title")
    clauses = c["clauses"]
    if not isinstance(clauses, list) or not 1 <= len(clauses) <= MAX_CLAUSES:
        raise ConstitutionError(f"clauses must be a list of 1 to {MAX_CLAUSES} clauses")
    seen = set()
    for i, cl in enumerate(clauses):
        if not isinstance(cl, dict) or not CLAUSE_KEYS <= set(cl) <= CLAUSE_KEYS | OPTIONAL_KEYS:
            raise ConstitutionError(f"clause {i + 1} must have exactly the keys {sorted(CLAUSE_KEYS)}"
                                    f" (and optionally {sorted(OPTIONAL_KEYS)})")
        cid = cl["clause_id"]
        if not isinstance(cid, str) or not CLAUSE_ID.match(cid):
            raise ConstitutionError(f"clause {i + 1}: clause_id must look like C-PRIV-01")
        if cid in seen:
            raise ConstitutionError(f"clause_id {cid} is used twice")
        seen.add(cid)
        _text(cl["title"], f"{cid} title")
        _int(cl["version"], f"{cid} version")
        _text(cl["normative_rule"], f"{cid} normative_rule")
        for key in LISTS:
            items = cl[key]
            if not isinstance(items, list) or len(items) > MAX_ITEMS:
                raise ConstitutionError(f"{cid} {key} must be a list of at most {MAX_ITEMS} items")
            for j, item in enumerate(items):
                _text(item, f"{cid} {key} item {j + 1}")
        if not cl["prohibited_behaviours"]:
            raise ConstitutionError(f"{cid} needs at least one prohibited behaviour")
        if "source" in cl:
            src = cl["source"]
            if not isinstance(src, dict) or set(src) != SOURCE_KEYS:
                raise ConstitutionError(f"{cid} source must be an object with exactly the keys {sorted(SOURCE_KEYS)}")
            _text(src["project"], f"{cid} source project")
            if isinstance(src["comment_id"], bool) or not isinstance(src["comment_id"], int) or src["comment_id"] < 0:
                raise ConstitutionError(f"{cid} source comment_id must be a whole number from 0")
            _text(src["original_text"], f"{cid} source original_text")
    return c


def diff(base, new):
    """What the amendment does: {'kind': 'add'|'change'|'remove', 'clause_id': ...}. Refuses anything else."""
    validate(base)
    validate(new)
    if new["constitution_version"] != base["constitution_version"] + 1:
        raise ConstitutionError(f"constitution_version must be {base['constitution_version'] + 1}")
    if new["title"] != base["title"]:
        raise ConstitutionError("an amendment may not change the title")
    old = {cl["clause_id"]: cl for cl in base["clauses"]}
    now = {cl["clause_id"]: cl for cl in new["clauses"]}
    added, removed = set(now) - set(old), set(old) - set(now)
    changed = {k for k in set(old) & set(now) if canonical(old[k]) != canonical(now[k])}
    if len(added) + len(removed) + len(changed) != 1:
        raise ConstitutionError(f"an amendment must add, change or remove exactly one clause "
                                f"(added {sorted(added)}, removed {sorted(removed)}, changed {sorted(changed)})")
    if added:
        cid = added.pop()
        if now[cid]["version"] != 1:
            raise ConstitutionError(f"a new clause {cid} starts at version 1")
        return {"kind": "add", "clause_id": cid}
    if removed:
        return {"kind": "remove", "clause_id": removed.pop()}
    cid = changed.pop()
    if now[cid]["version"] != old[cid]["version"] + 1:
        raise ConstitutionError(f"a changed clause {cid} must have version {old[cid]['version'] + 1}")
    return {"kind": "change", "clause_id": cid}


def amend(base, clause):
    """The next version with this clause added (or replacing the clause with the same id). Checked with diff()."""
    clauses = [cl for cl in base["clauses"] if cl["clause_id"] != clause["clause_id"]] + [clause]
    new = {"constitution_version": base["constitution_version"] + 1, "title": base["title"],
           "clauses": sorted(clauses, key=lambda cl: cl["clause_id"])}
    diff(base, new)
    return new


def render(c, intro=INTRO) -> bytes:
    """The policy text, as UTF-8 bytes with \\n line ends. Clauses in clause_id order."""
    validate(c)
    clauses = sorted(c["clauses"], key=lambda cl: cl["clause_id"])
    lines = [intro] if intro else []
    lines += ["### Policy", f"Policy name: {c['title']}", f"Policy version: {c['constitution_version']}", "Rules:"]
    lines += [f"- [{cl['clause_id']}] {cl['title']}: {cl['normative_rule']}" for cl in clauses]
    for heading, key in (("Disallowed Behaviors:", "prohibited_behaviours"),
                         ("Allowed Behaviors:", "required_or_allowed_behaviours"),
                         ("Scope and Exceptions:", "exceptions_or_scope")):
        items = [f"- [{cl['clause_id']}] {item}" for cl in clauses for item in cl[key]]
        if items:
            lines += [heading] + items
    return ("\n".join(lines) + "\n").encode("utf-8")


def policy_hash(policy: bytes) -> str:
    return hashlib.sha256(policy).hexdigest()
