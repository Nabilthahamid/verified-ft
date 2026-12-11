"""Operator commands (run on the server, same environment variables as server.app):
  python -m server.admin master-key             print a new master key (put it in VFT_MASTER_KEY, keep a backup)
  python -m server.admin deploy                 deploy the contract once; put the printed address in VFT_CONTRACT
  python -m server.admin add-user               make a user token, add its hash to the chain, print the token once
  python -m server.admin verify RUN_ID          rebuild the hash chain of a run and compare it with the contract
  python -m server.admin retry RUN_ID           replay a submitted or checker_failed run again (up to 3 attempts)
  python -m server.admin gas                    deploy on an in-memory chain and print the gas of each kind of entry
"""
import os, secrets, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from common.chainrecord import owner_id


def main(argv):
    cmd = argv[0] if argv else ""
    if cmd == "master-key":
        from common.crypt import new_key
        print(new_key().hex())
    elif cmd == "deploy":
        from web3 import Web3
        from common.chainrecord import ChainRecord
        w3 = Web3(Web3.HTTPProvider(os.environ.get("VFT_RPC", "http://127.0.0.1:8545")))
        print(ChainRecord.deploy(w3, os.environ.get("VFT_SENDER") or w3.eth.accounts[0]).c.address)
    elif cmd == "add-user":
        from server.app import build_service_from_env
        svc = build_service_from_env()
        token = secrets.token_urlsafe(32)
        svc.rec.add_user(owner_id(token))
        print(token)
    elif cmd in ("verify", "retry"):
        from server.app import build_service_from_env
        svc = build_service_from_env()
        if cmd == "verify":
            print(*svc.rec.verify(argv[1]))
        else:
            print(svc.process(argv[1]))
    elif cmd == "gas":
        from web3 import Web3, EthereumTesterProvider
        from common.chainrecord import ChainRecord, canonical, payload_hash
        w3 = Web3(EthereumTesterProvider())
        rec = ChainRecord.deploy(w3, w3.eth.accounts[0])
        rec.add_user(owner_id("t"))
        ph = payload_hash(canonical({}))
        gas = {}

        def used(fn_name, send):
            before = w3.eth.block_number
            send()
            gas[fn_name] = w3.eth.get_block(before + 1)["gasUsed"]
        used("start", lambda: rec.start("g1", owner_id("t"), ph, "cid"))
        for k in ("locked", "rows_picked", "seed_made", "log_piece", "checkpoint", "finished", "submitted", "verdict"):
            used(k, lambda k=k: rec.append("g1", k, ph, "cid"))
        for k, v in gas.items():
            print(f"{k:12} {v}")
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
