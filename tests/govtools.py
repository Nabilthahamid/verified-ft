"""Shared by the governance, gate and experiment tests: an in-memory chain with Governance, an in-memory IPFS
holding constitution V1, three test teams (keys made here, never saved) and a full vote."""
import json, os
from eth_account import Account
from web3 import Web3, EthereumTesterProvider
from common import constitution as con
from common import govrecord as gr
from common.chainrecord import canonical
from common.govrecord import GovRecord, advance
from server.ipfs import MemoryIpfs

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DISC, VOTE, DELAY = 10, 10, 5


def v1():
    with open(os.path.join(ROOT, "experiment", "constitutions", "v1.json"), encoding="utf-8") as f:
        return json.load(f)


def amendment():
    with open(os.path.join(ROOT, "experiment", "amendments", "c-pol-01.json"), encoding="utf-8") as f:
        return json.load(f)


def setup(teams=3, ipfs=None):
    w3 = Web3(EthereumTesterProvider())
    ipfs = ipfs or MemoryIpfs()
    keys = [Account.create() for _ in range(teams)]
    body = canonical(v1())
    cid = ipfs.add(body)
    g = GovRecord.deploy(w3, w3.eth.accounts[0], [k.address for k in keys], con.file_hash(v1()), cid, DISC, VOTE, DELAY)
    return w3, g, ipfs, keys


def store(ipfs, c):
    body = canonical(c)
    return con.file_hash(c), ipfs.add(body)


def pass_amendment(w3, g, ipfs, keys, new):
    """Propose `new`, all teams vote yes, finish, wait, activate. Returns the proposal id."""
    fh, cid = store(ipfs, new)
    base = g.active_version()
    k = keys[0]
    g.propose(base, fh, cid, k.address, gr.sign_propose(k.key, g.address, g.chain_id, g.nonce(k.address), base, fh, cid))
    pid = g.proposal_count()
    advance(w3, DISC + 1)
    for k in keys:
        g.vote(pid, True, k.address, gr.sign_vote(k.key, g.address, g.chain_id, pid, True, fh))
    advance(w3, VOTE + 1)
    g.finish(pid)
    advance(w3, DELAY + 1)
    g.activate(pid)
    return pid
