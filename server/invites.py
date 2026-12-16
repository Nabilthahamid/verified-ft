"""The invite tree: who invited whom, one-use invite codes, and blocked accounts.

Everything is one append-only file (invites.jsonl). Each line holds the hash of the line before it, so an edited, removed
or reordered line is noticed when the file is read. Lines cut off the END are not noticed: keep backups. The current
state is rebuilt from the lines. The server and the operator's tool (scripts/invites.py) may use the file at the same
time: every read catches up with it and every write holds a lock file. Codes are stored only as hashes."""
import contextlib, hashlib, json, os, secrets, threading, time

from server.errors import HttpError

DAY = 86400
WAIT_DAYS = 182          # a member makes one code per this many days, the first one this long after joining
CODE_DAYS = 30           # an unused code stops working after this
START = "0" * 64


class TreeError(Exception):
    """The request makes no sense, or the file is damaged."""


def code_hash(code):
    return hashlib.sha256(code.strip().encode()).hexdigest()


def clean_name(name):
    name = " ".join("".join(c for c in str(name or "") if c.isprintable()).split())[:60]
    if not name:
        raise HttpError(400, "say who the code is for")
    return name


class InviteBook:
    def __init__(self, folder, clock=time.time, wait_days=WAIT_DAYS, code_days=CODE_DAYS):
        os.makedirs(folder, exist_ok=True)
        self.path = os.path.join(folder, "invites.jsonl")
        self.clock, self.wait, self.life = clock, wait_days * DAY, code_days * DAY
        self.thread_lock = threading.RLock()
        self._reset()
        with self.thread_lock:
            self._read()

    # ---------- the file ----------
    def _reset(self):
        self.accounts, self.owners, self.codes = {}, {}, {}
        self.head, self.offset = START, 0

    def _read(self):
        """Apply the lines added since the last read. A half-written last line is left for later."""
        try:
            with open(self.path, "rb") as f:
                if f.seek(0, os.SEEK_END) < self.offset:
                    raise TreeError(f"{self.path} became shorter: restore it from a backup")
                f.seek(self.offset)
                data = f.read()
        except FileNotFoundError:
            if self.offset:
                raise TreeError(f"{self.path} is gone: restore it from a backup")
            return
        for line in data[:data.rfind(b"\n") + 1].splitlines(keepends=True):
            try:
                event = json.loads(line)
                stated = event.pop("hash")
                good = event["prev"] == self.head and stated == self._digest(event)
            except (ValueError, KeyError, TypeError, AttributeError):
                good = False
            if not good:
                raise TreeError(f"{self.path} was changed or damaged: restore it from a backup")
            self._apply(event)
            self.head = stated
            self.offset += len(line)

    @staticmethod
    def _digest(event):
        return hashlib.sha256(json.dumps(event, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @contextlib.contextmanager
    def _writing(self):
        """One writer at a time, across threads and processes, with the newest state."""
        lock = self.path + ".lock"
        with self.thread_lock:
            for _ in range(200):
                try:
                    os.close(os.open(lock, os.O_CREAT | os.O_EXCL))
                    break
                except (FileExistsError, PermissionError):
                    time.sleep(0.05)
            else:
                raise TreeError(f"{lock} is in the way: delete it if no server or tool is running")
            try:
                self._read()
                yield
            finally:
                os.remove(lock)

    def _write(self, kind, **fields):
        event = {"kind": kind, "at": int(self.clock()), "prev": self.head, **fields}
        line = json.dumps({**event, "hash": self._digest(event)}, sort_keys=True).encode() + b"\n"
        with open(self.path, "ab") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())
        self._read()

    def _apply(self, e):
        kind = e["kind"]
        if kind == "account":
            self.accounts[e["id"]] = {"id": e["id"], "name": e["name"], "inviter": e["inviter"], "joined": e["at"],
                                      "blocked": None, "frozen": None}
            self.owners[e["owner"]] = e["id"]
            if e.get("code"):
                self.codes[e["code"]]["used_by"] = e["id"]
        elif kind == "code":
            self.codes[e["code"]] = {"by": e["by"], "for": e["for"], "made": e["at"], "used_by": None, "revoked": False}
        elif kind == "revoke":
            self.codes[e["code"]]["revoked"] = True
        elif kind == "block":
            self.accounts[e["id"]]["blocked"] = e["reason"]
            if e.get("freeze"):
                self.accounts[e["freeze"]]["frozen"] = e["id"]          # remembered, so unblocking can undo it
        elif kind == "unblock":
            self.accounts[e["id"]]["blocked"] = None
            for a in self.accounts.values():
                if a["frozen"] == e["id"]:
                    a["frozen"] = None

    # ---------- accounts and codes ----------
    def _add_account(self, owner, name, inviter, code=None):
        ident = f"u{len(self.accounts) + 1:04d}"
        self._write("account", id=ident, owner=owner, name=name, inviter=inviter, code=code)
        return ident

    def enroll(self, owner, name="added by the operator"):
        """The account id of this owner; a user the operator added directly gets one (with no inviter) on first sight."""
        with self.thread_lock:
            self._read()
            if owner in self.owners:
                return self.owners[owner]
        with self._writing():
            return self.owners.get(owner) or self._add_account(owner, name, None)

    def check(self, owner):
        """Refuse a blocked account."""
        ident = self.enroll(owner)
        reason = self.accounts[ident]["blocked"]
        if reason is not None:
            raise HttpError(403, f"this account is blocked: {reason}")
        return ident

    def status(self, code):
        c = self.codes[code]
        if c["used_by"]:
            return "used"
        if c["revoked"] or (c["by"] and self.accounts[c["by"]]["blocked"] is not None):
            return "cancelled"
        return "expired" if self.clock() - c["made"] > self.life else "open"

    def next_code_at(self, ident):
        made = [c["made"] for c in self.codes.values() if c["by"] == ident]      # a lost or expired code still counts
        return max(made, default=self.accounts[ident]["joined"]) + self.wait

    def make_code(self, name, by=None):
        """A new one-use code. `by` is the member who invites; None is the operator, who has no time limit."""
        name = clean_name(name)
        with self._writing():
            if by:
                a = self.accounts[by]
                if a["blocked"] is not None:
                    raise HttpError(403, "this account is blocked")
                if a["frozen"]:
                    raise HttpError(403, "the operator has stopped your invitations")
                when = self.next_code_at(by)
                if self.clock() < when:
                    raise HttpError(429, f"you can make your next code on {time.strftime('%d %b %Y', time.gmtime(when))}")
            code = secrets.token_urlsafe(12)
            self._write("code", code=code_hash(code), by=by, **{"for": name})
        return code

    def redeem(self, code, make_account):
        """Use a code once. make_account() creates the user and returns its owner id; it runs only if the code is good."""
        key = code_hash(code) if isinstance(code, str) else ""
        with self._writing():
            if key not in self.codes or self.status(key) != "open":
                raise HttpError(403, "that invite code is not right, or it was already used")
            c = self.codes[key]
            return self._add_account(make_account(), c["for"], c["by"], key)

    def add_open(self, owner):
        with self._writing():
            return self._add_account(owner, "open sign-up", None)

    # ---------- what a member and the operator see ----------
    def about(self, ident):
        """What one member may see: their inviter, the people they invited themselves, and their own codes."""
        with self.thread_lock:
            self._read()
            a = self.accounts[ident]
            inviter = self.accounts[a["inviter"]]["name"] if a["inviter"] else None
            return {"id": ident, "name": a["name"], "inviter": inviter, "joined": a["joined"],
                    "stopped": bool(a["frozen"]), "next_code_at": self.next_code_at(ident),
                    "can_invite": not a["frozen"] and self.clock() >= self.next_code_at(ident),
                    "invited": [{"name": x["name"], "joined": x["joined"], "blocked": x["blocked"] is not None}
                                for x in self.accounts.values() if x["inviter"] == ident],
                    "codes": [{"for": c["for"], "made": c["made"], "status": self.status(k)}
                              for k, c in self.codes.items() if c["by"] == ident]}

    def below(self, ident):
        """Everyone invited by this account, directly or through others."""
        out, todo = [], [ident]
        while todo:
            parent = todo.pop()
            kids = [i for i, a in self.accounts.items() if a["inviter"] == parent]
            out += kids
            todo += kids
        return out

    def tree(self):
        with self.thread_lock:
            self._read()
            lines = []

            def walk(parent, depth):
                for i, a in self.accounts.items():
                    if a["inviter"] == parent:
                        notes = (f"  BLOCKED: {a['blocked']}" if a["blocked"] is not None else "") + ("  cannot invite" if a["frozen"] else "")
                        lines.append(f"{'    ' * depth}{i}  {a['name']}  ({time.strftime('%d %b %Y', time.gmtime(a['joined']))}){notes}")
                        walk(i, depth + 1)
            walk(None, 0)
            for k, c in self.codes.items():
                if self.status(k) == "open":
                    lines.append(f"open code {k[:8]} for {c['for']}, made by {c['by'] or 'the operator'}")
            return "\n".join(lines) or "nobody yet"

    # ---------- operator actions ----------
    def _known(self, ident):
        if ident not in self.accounts:
            raise TreeError(f"no account {ident}")

    def block(self, ident, reason, freeze_inviter=False, with_invited=False):
        """Block an account (and, if asked, everyone below it). Returns the ids blocked."""
        with self._writing():
            self._known(ident)
            targets = [ident] + (self.below(ident) if with_invited else [])
            for i in targets:
                freeze = self.accounts[i]["inviter"] if freeze_inviter and i == ident else None
                self._write("block", id=i, reason=str(reason)[:300], freeze=freeze)
        return targets

    def unblock(self, ident):
        with self._writing():
            self._known(ident)
            self._write("unblock", id=ident)

    def revoke(self, prefix):
        with self._writing():
            found = [k for k in self.codes if len(prefix) >= 6 and k.startswith(prefix) and self.status(k) == "open"]
            if len(found) != 1:
                raise TreeError("give the first 8 characters of one open code (see: tree)")
            self._write("revoke", code=found[0])
