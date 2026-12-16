"""The operator's tool for the invite tree. It may be used while the server is running.

  python scripts/invites.py make "Rahim"                       a one-use code for Rahim
  python scripts/invites.py tree                               who invited whom, and the open codes
  python scripts/invites.py block u0004 --reason "..."         block an account
        --freeze-inviter   also stop the person who invited them from inviting
        --with-invited     also block everyone below them
  python scripts/invites.py unblock u0004                      undo (also lifts the stop on the inviter)
  python scripts/invites.py revoke 3fa9c1d2                    cancel an unused code"""
import argparse, os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from server.errors import HttpError
from server.invites import InviteBook, TreeError


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--data", default=os.path.join(os.path.expanduser("~"), ".vft", "server"), help="the server data folder")
    sub = a.add_subparsers(dest="cmd", required=True)
    sub.add_parser("make").add_argument("name")
    sub.add_parser("tree")
    b = sub.add_parser("block")
    b.add_argument("id")
    b.add_argument("--reason", required=True)
    b.add_argument("--freeze-inviter", action="store_true")
    b.add_argument("--with-invited", action="store_true")
    sub.add_parser("unblock").add_argument("id")
    sub.add_parser("revoke").add_argument("code")
    a = a.parse_args(argv)
    try:
        book = InviteBook(a.data)
        if a.cmd == "make":
            print(f"One-use code for {a.name} (shown once, works for {book.life // 86400} days):\n{book.make_code(a.name)}")
        elif a.cmd == "tree":
            print(book.tree())
        elif a.cmd == "block":
            print("Blocked: " + ", ".join(book.block(a.id, a.reason, a.freeze_inviter, a.with_invited)))
        elif a.cmd == "unblock":
            book.unblock(a.id)
            print(f"Unblocked {a.id}")
        else:
            book.revoke(a.code)
            print("Code cancelled")
    except (TreeError, HttpError) as e:
        sys.exit(getattr(e, "message", str(e)))


if __name__ == "__main__":
    main()
