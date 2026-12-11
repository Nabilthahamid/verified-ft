"""Seed from the user's locked inputs plus a public random number that did not exist yet at lock time.
Standard library only. The network call can be replaced in tests."""
import hashlib, json, time, urllib.request

BASE = "https://api.drand.sh/52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971"  # quicknet


def get(path, base=BASE):
    with urllib.request.urlopen(base + path, timeout=10) as r:
        return json.load(r)


def round_at(t, genesis_time, period):
    """The drand round that is current at unix time t (round 1 starts at genesis_time)."""
    return int((t - genesis_time) // period) + 1


def future_round(seconds_ahead=60, fetch=get, now=time.time):
    info = fetch("/info")                      # JSON fields used: genesis_time, period
    return round_at(now() + seconds_ahead, info["genesis_time"], info["period"])


def time_of(rnd, fetch=get):
    """The moment (unix time) a round is published."""
    info = fetch("/info")
    return info["genesis_time"] + (rnd - 1) * info["period"]


def randomness(rnd, fetch=get):
    return fetch(f"/public/{rnd}")["randomness"]   # hex text; the request fails until that round exists


def make_seed(lock_hash, rnd, fetch=get):
    return hashlib.sha256(f"{lock_hash}|{rnd}|{randomness(rnd, fetch)}".encode()).hexdigest()
