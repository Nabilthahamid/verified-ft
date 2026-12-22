"""Collective Constitutional AI (CCAI) public-input data -> two virtual governance caucuses and their ballots.

Source: Huang et al., "Collective Constitutional AI: Aligning a Language Model with Public Input", ACM FAccT 2024,
and the public data repository https://github.com/saffronh/ccai (clean_votes.csv, clean_comments.csv). The README there
says group-id 0 is Polis group A and group-id 1 is Polis group B. We use those published labels as they are: no new
clustering, no invented opinions.

  load(folder)          parse and validate the two CSV files (a real CSV parser; vote 1 agree, -1 disagree, 0 pass,
                        empty = the participant did not vote on that statement, which is NOT a pass)
  support(data)         per statement and group: agree/disagree/pass counts, support = agree / (agree+disagree+pass),
                        the non-pass rate agree / (agree+disagree), and group-aware consensus GAC = p_A * p_B
  ballot(counts)        one caucus ballot from one group's recorded votes (rule RULE below). No randomness, no AI.
  decision(ballots)     the consortium rule for two caucuses: both YES approves, any NO rejects, else deferred
  caucuses(...)         the two caucus entities (simulation actors, never people) with an evidence profile and hash
  caucus_key(master, id) each caucus's signing key, derived from VFT_MASTER_KEY with a fixed label (no new secret)

The caucuses are aggregate simulation actors derived from a 2023 U.S. public-input process. They are not registered
people, not research teams, and they do not represent any other population."""
import csv
import hashlib
import hmac
import json
import os

FILES = ("clean_votes.csv", "clean_comments.csv")
GROUPS = {0: "Polis Group A", 1: "Polis Group B"}
CAUCUS_IDS = {0: "CVC-CCAI-A", 1: "CVC-CCAI-B"}
MIN_VOTES = 20                    # prototype quality rule: fewer recorded votes in a group -> no automatic ballot
RULE = "ccai_group_vote_aggregation_v1"
BALLOT_RULE = ("valid_votes < 20 -> ABSTAIN_INSUFFICIENT_DATA; support > 0.50 -> YES; support < 0.50 -> NO; "
               "support = 0.50 -> ABSTAIN_TIE, where support = agree / (agree + disagree + pass)")
DECISION_RULE = "both caucuses YES -> APPROVED; any NO -> REJECTED; otherwise DEFERRED (insufficient evidence or tie)"
YES, NO, ABSTAIN_DATA, ABSTAIN_TIE = "YES", "NO", "ABSTAIN_INSUFFICIENT_DATA", "ABSTAIN_TIE"
APPROVED, REJECTED, DEFERRED = "APPROVED", "REJECTED", "DEFERRED"
VOTE_COLUMNS = ("participant", "xid", "group-id", "n-comments", "n-votes", "n-agree", "n-disagree")
COMMENT_COLUMNS = ("comment-id", "moderated", "comment-body", "group_0_consensus", "group_1_consensus")
TOLERANCE = 1e-9
N_SECP256K1 = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
KEY_LABEL = b"V-AIS virtual caucus signing key v1/"


class DataError(ValueError):
    pass


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _read(path):
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))
    if not rows:
        raise DataError(f"{os.path.basename(path)} is empty")
    return rows[0], rows[1:]


def load(folder):
    """{"statements": {id: {...}}, "votes": {participant: {"group": g, "votes": {id: 1|-1|0}}}, "audit": {...}}.
    Raises DataError on anything that does not match the published format."""
    head, rows = _read(os.path.join(folder, "clean_comments.csv"))
    missing = [c for c in COMMENT_COLUMNS if c not in head]
    if missing:
        raise DataError(f"clean_comments.csv lacks columns {missing}")
    col = {c: head.index(c) for c in head}
    statements, excluded = {}, []
    for r in rows:
        if len(r) != len(head):
            raise DataError("clean_comments.csv has a row with the wrong number of fields")
        sid = int(r[col["comment-id"]])
        text = r[col["comment-body"]].strip()
        if sid in statements:
            raise DataError(f"comment-id {sid} appears twice")
        if int(r[col["moderated"]]) <= 0 or not text:
            excluded.append(sid)
            continue
        statements[sid] = {"comment_id": sid, "text": text, "author_id": r[col.get("author-id", 0)],
                           "published": {0: float(r[col["group_0_consensus"]]), 1: float(r[col["group_1_consensus"]])}}
    head, rows = _read(os.path.join(folder, "clean_votes.csv"))
    missing = [c for c in VOTE_COLUMNS if c not in head]
    if missing:
        raise DataError(f"clean_votes.csv lacks columns {missing}")
    vcols = [(i, int(h)) for i, h in enumerate(head) if h.isdigit()]
    unknown = [s for _, s in vcols if s not in statements and s not in excluded]
    if unknown:
        raise DataError(f"vote columns without a statement: {unknown[:10]}")
    gi, pi = head.index("group-id"), head.index("participant")
    votes, values = {}, {"1.0": 0, "-1.0": 0, "0.0": 0, "": 0}
    for r in rows:
        if len(r) != len(head):
            raise DataError("clean_votes.csv has a row with the wrong number of fields")
        pid = r[pi]
        if pid in votes:
            raise DataError(f"participant {pid} appears twice")
        if r[gi] not in ("0", "1"):
            raise DataError(f"participant {pid} has group-id {r[gi]!r}, expected 0 or 1")
        mine = {}
        for i, sid in vcols:
            x = r[i].strip()
            if x not in values:
                raise DataError(f"unexpected vote value {x!r}")
            values[x] += 1
            if x and sid in statements:                      # empty = not seen: kept apart from a pass
                mine[sid] = int(float(x))
        votes[pid] = {"group": int(r[gi]), "votes": mine}
    audit = {"participants": len(votes),
             "participants_per_group": {g: sum(v["group"] == g for v in votes.values()) for g in GROUPS},
             "statements": len(statements), "statements_excluded": sorted(excluded),
             "vote_columns": len(vcols), "cells": {"agree": values["1.0"], "disagree": values["-1.0"],
                                                   "pass": values["0.0"], "not_seen": values[""]}}
    return {"statements": statements, "votes": votes, "audit": audit}


def counts(data):
    """{(statement id, group): (agree, disagree, pass)} from the recorded votes only."""
    out = {(s, g): [0, 0, 0] for s in data["statements"] for g in GROUPS}
    for v in data["votes"].values():
        for sid, x in v["votes"].items():
            out[(sid, v["group"])][{1: 0, -1: 1, 0: 2}[x]] += 1
    return {k: tuple(c) for k, c in out.items()}


def rates(a, d, p):
    n = a + d + p
    return {"agree": a, "disagree": d, "pass": p, "valid_votes": n,
            "support": a / n if n else None, "support_nonpass": a / (a + d) if a + d else None}


def support(data):
    """One row per statement, in comment-id order, with both groups' counts, rates, GAC and the check against the
    published group_g_consensus columns."""
    c = counts(data)
    rows = []
    for sid in sorted(data["statements"]):
        st = data["statements"][sid]
        groups = {g: rates(*c[(sid, g)]) for g in GROUPS}
        ps = [groups[g]["support"] for g in GROUPS]
        gac = ps[0] * ps[1] if None not in ps else None
        diff = max((abs(groups[g]["support"] - st["published"][g]) for g in GROUPS if groups[g]["support"] is not None),
                   default=0.0)
        rows.append({"comment_id": sid, "text": st["text"], "author_id": st["author_id"], "groups": groups,
                     "gac": gac, "published_consensus": st["published"], "max_diff_from_published": diff,
                     "matches_published": diff <= TOLERANCE,
                     "eligible": all(groups[g]["valid_votes"] >= MIN_VOTES for g in GROUPS)})
    return rows


def ballot(group_rates):
    n, s = group_rates["valid_votes"], group_rates["support"]
    if n < MIN_VOTES:
        return ABSTAIN_DATA
    if s > 0.5:
        return YES
    if s < 0.5:
        return NO
    return ABSTAIN_TIE


def decision(ballots):
    """ballots: the two caucus ballots. APPROVED only if both are YES."""
    ballots = list(ballots)
    if len(ballots) != len(GROUPS):
        raise ValueError("one ballot per caucus is needed")
    if NO in ballots:
        return REJECTED
    if all(b == YES for b in ballots):
        return APPROVED
    return DEFERRED


def evidence(row, group, manifest):
    """The full record behind one caucus ballot on one statement."""
    r = row["groups"][group]
    return {"caucus_id": CAUCUS_IDS[group], "source_group_id": group, "comment_id": row["comment_id"],
            "statement": row["text"], "source_commit": manifest["source_commit"],
            "source_data_hashes": manifest["files"], "agree": r["agree"], "disagree": r["disagree"], "pass": r["pass"],
            "valid_votes": r["valid_votes"], "support": r["support"], "support_nonpass": r["support_nonpass"],
            "gac": row["gac"], "ballot_rule": RULE, "ballot_rule_text": BALLOT_RULE, "ballot": ballot(r)}


def proposal_record(row, manifest):
    ev = [evidence(row, g, manifest) for g in GROUPS]
    return {"comment_id": row["comment_id"], "statement": row["text"], "ballots": ev,
            "decision": decision(e["ballot"] for e in ev), "decision_rule": DECISION_RULE}


# ---------- choosing statements by fixed rules ----------
def disagreement_candidate(rows):
    """The eligible statement whose two ballots differ (one group above 0.5, the other below) with the largest gap
    between the groups' support. None if there is no such statement."""
    split = [r for r in rows if r["eligible"] and {ballot(r["groups"][g]) for g in GROUPS} == {YES, NO}]
    return max(split, key=lambda r: (abs(r["groups"][0]["support"] - r["groups"][1]["support"]), -r["comment_id"]),
               default=None)


def largest_gap(rows):
    """The literal rule (largest support gap among eligible statements), reported for comparison."""
    ok = [r for r in rows if r["eligible"]]
    return max(ok, key=lambda r: (abs(r["groups"][0]["support"] - r["groups"][1]["support"]), -r["comment_id"]))


def deferred_candidate(rows):
    """The highest-GAC statement that fails the evidence rule in at least one group (exploratory only)."""
    low = [r for r in rows if not r["eligible"] and r["gac"] is not None]
    return max(low, key=lambda r: (r["gac"], -r["comment_id"]), default=None)


def gac_rank(rows, comment_id):
    """1-based rank by GAC among eligible statements."""
    ranked = sorted((r for r in rows if r["eligible"]), key=lambda r: (-r["gac"], r["comment_id"]))
    return next((i for i, r in enumerate(ranked, 1) if r["comment_id"] == comment_id), None)


# ---------- the caucuses ----------
def profile(rows, group, k=5):
    """An evidence table for one group: no prose, no labels beyond Group A / Group B."""
    other = 1 - group
    ok = [r for r in rows if r["eligible"]]
    def item(r, why):
        return {"comment_id": r["comment_id"], "statement": r["text"], "why": why,
                "support": r["groups"][group]["support"], "other_support": r["groups"][other]["support"],
                "valid_votes": r["groups"][group]["valid_votes"], "gac": r["gac"]}
    by = lambda f: sorted(ok, key=lambda r: (f(r), r["comment_id"]))
    return ([item(r, "highest support in this group") for r in by(lambda r: -r["groups"][group]["support"])[:k]]
            + [item(r, "most above the other group") for r in
               by(lambda r: -(r["groups"][group]["support"] - r["groups"][other]["support"]))[:k]]
            + [item(r, "high support in both groups (GAC)") for r in by(lambda r: -r["gac"])[:k]]
            + [item(r, "lowest support in this group") for r in by(lambda r: r["groups"][group]["support"])[:k]])


def caucuses(rows, manifest, created_at):
    out = []
    for g in GROUPS:
        body = {"caucus_id": CAUCUS_IDS[g], "display_name": f"CCAI-derived Virtual Caucus {'AB'[g]}",
                "actor_type": "VIRTUAL_GOVERNANCE_CAUCUS", "simulation": True,
                "source_project": "Collective Constitutional AI", "source_repository": manifest["repository"],
                "source_commit": manifest["source_commit"], "source_group_id": g, "source_group_label": GROUPS[g],
                "source_data_hashes": manifest["files"], "source_participants": manifest["audit"]["participants_per_group"][g],
                "aggregation_algorithm": RULE, "ballot_rule": BALLOT_RULE, "profile": profile(rows, g)}
        body["profile_hash"] = "sha256:" + hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        body["created_at"] = created_at
        out.append(body)
    return out


def caucus_key(master_key: bytes, caucus_id: str) -> bytes:
    """A secp256k1 private key for a caucus, derived from the master key with a fixed label (no new secret)."""
    for i in range(256):
        k = hmac.new(master_key, KEY_LABEL + caucus_id.encode() + bytes([i]), hashlib.sha256).digest()
        if 0 < int.from_bytes(k, "big") < N_SECP256K1:
            return k
    raise ValueError("no valid key")                                         # pragma: no cover


def manifest(folder, repository, commit):
    files = {name: "sha256:" + sha256_file(os.path.join(folder, name)) for name in FILES}
    return {"repository": repository, "source_commit": commit, "files": files}
