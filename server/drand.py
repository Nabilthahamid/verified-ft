"""Seed from the user's locked inputs plus a public random number that did not exist yet at lock time.
Every number is checked against drand's public key, so a lying network or website cannot choose the seed.
The network call can be replaced in tests."""
import hashlib, json, time, urllib.request

BASE = "https://api.drand.sh/52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971"  # quicknet

# the public key of that chain, written here so that whoever answers the request cannot supply their own
PUBLIC_KEY = ("83cf0f2896adee7eb8b5f01fcad3912212c437e0073e911fb90022d3e760183c8c4b450b6a0a6c3ac6a5776a2d106451"
              "0d1fec758c921cc22b0e17e63aaf4bcb5ed66304de9cf809bd274ca73bab4af5a6e9c76a4bc09e76eae8991ef5ece45a")
SIGNATURE_TAG = b"BLS_SIG_BLS12381G1_XMD:SHA-256_SSWU_RO_NUL_"          # scheme bls-unchained-g1-rfc9380


class ForgedBeacon(ValueError):
    pass


def check_round(rnd, answer):
    """Raise ForgedBeacon unless `answer` really is drand's value for round `rnd`."""
    from py_ecc.bls.g2_primitives import subgroup_check
    from py_ecc.bls.hash_to_curve import hash_to_G1
    from py_ecc.bls.point_compression import G1Compressed, G2Compressed, decompress_G1, decompress_G2
    from py_ecc.optimized_bls12_381 import FQ12, G2, final_exponentiate, neg, pairing
    try:
        raw = bytes.fromhex(answer["signature"])
        if len(raw) != 48 or answer["randomness"] != hashlib.sha256(raw).hexdigest():
            raise ForgedBeacon(f"drand round {rnd}: the random number does not belong to its signature")
        signature = decompress_G1(G1Compressed(int.from_bytes(raw, "big")))
        key = decompress_G2(G2Compressed((int(PUBLIC_KEY[:96], 16), int(PUBLIC_KEY[96:], 16))))
        if not subgroup_check(signature):
            raise ForgedBeacon(f"drand round {rnd}: not a valid signature")
        message = hash_to_G1(hashlib.sha256(int(rnd).to_bytes(8, "big")).digest(), SIGNATURE_TAG, hashlib.sha256)
        product = pairing(key, message, False) * pairing(neg(G2), signature, False)
    except ForgedBeacon:
        raise
    except Exception as e:
        raise ForgedBeacon(f"drand round {rnd}: the answer cannot be read ({type(e).__name__})") from None
    if final_exponentiate(product) != FQ12.one():
        raise ForgedBeacon(f"drand round {rnd}: the signature is not drand's")


def _read(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.load(r)


def get(path, base=BASE, read=_read):
    answer = read(base + path)
    if path.startswith("/public/"):
        check_round(int(path.rsplit("/", 1)[1]), answer)
    return answer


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
