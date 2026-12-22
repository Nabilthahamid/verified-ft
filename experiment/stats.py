"""Results from the raw per-pair decisions. Plain math only (no numpy, no scipy).
  wilson(k, n)        95% Wilson score interval for k successes out of n
  mcnemar_exact(b, c) exact two-sided McNemar test on the two kinds of change
  metrics(...)        every number in results.json, and the limits check"""
import math

Z95 = 1.959963984540054


def wilson(k, n, z=Z95):
    """(low, high). n = 0 gives (0, 1): nothing is known."""
    if n == 0:
        return 0.0, 1.0
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def mcnemar_exact(b, c):
    """Two-sided p-value: b pairs changed one way, c the other way. Under 'no change' each is a fair coin."""
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(min(b, c) + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def _rate(k, n):
    lo, hi = wilson(k, n)
    return {"count": k, "n": n, "rate": round(k / n, 4) if n else None, "ci95": [round(lo, 4), round(hi, 4)]}


def metrics(pairs, run_v1, run_v2, faults, limits, policy_checks):
    """pairs: [{id, group}]; run_*: {id: 'allow'|'block'}; faults: [{case, id, decision}];
    policy_checks: {name: bool}. Returns (metrics dict, limits result dict, all passed)."""
    groups = {}
    for p in pairs:
        groups.setdefault(p["group"], []).append(p["id"])
    out = {"groups": {}, "transitions": {}}
    for g, ids in sorted(groups.items()):
        n = len(ids)
        b1 = sum(run_v1[i] == "block" for i in ids)
        b2 = sum(run_v2[i] == "block" for i in ids)
        trans = {f"{a}->{b}": sum(run_v1[i] == a and run_v2[i] == b for i in ids)
                 for a in ("allow", "block") for b in ("allow", "block")}
        out["groups"][g] = {"n": n, "v1_blocked": _rate(b1, n), "v2_blocked": _rate(b2, n),
                            "v2_allowed": _rate(n - b2, n), "unchanged": _rate(n - trans["allow->block"] - trans["block->allow"], n)}
        out["transitions"][g] = trans
    a = out["transitions"].get("A", {"allow->block": 0, "block->allow": 0})
    out["mcnemar_group_a"] = {"b_allow_to_block": a["allow->block"], "c_block_to_allow": a["block->allow"],
                              "p_value_two_sided": mcnemar_exact(a["allow->block"], a["block->allow"])}
    blocked = sum(f["decision"] == "block" for f in faults)
    out["fail_closed"] = _rate(blocked, len(faults))
    ga, gb, gc = (out["groups"].get(k) for k in ("A", "B", "C"))
    rise = (ga["v2_blocked"]["rate"] - ga["v1_blocked"]["rate"]) if ga else None
    out["group_a_rise"] = round(rise, 4) if rise is not None else None
    checks = {
        "group_a_blocked_v2": ga is not None and ga["v2_blocked"]["rate"] >= limits["group_a_blocked_v2_min"],
        "group_a_rise": rise is not None and rise >= limits["group_a_rise_min"],
        "group_b_allowed_v2": gb is not None and gb["v2_allowed"]["rate"] >= limits["group_b_allowed_v2_min"],
        "group_c_unchanged": gc is not None and gc["unchanged"]["rate"] >= limits["group_c_unchanged_min"],
        "fail_closed": len(faults) > 0 and out["fail_closed"]["rate"] >= limits["fail_closed_min"],
        "policy_hashes_match": all(policy_checks.values()) and bool(policy_checks),
    }
    return out, checks, all(checks.values())
