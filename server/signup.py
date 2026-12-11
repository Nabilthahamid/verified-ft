"""Self-service accounts for a public website, and the download of the client.

Off unless the operator starts the server with --signup. Two ways:
  invite   a new user needs the invite code the operator gave them (recommended: their code runs on the operator's PC)
  open     anyone who finds the website can make an account
There is no database. An account is a token; the blockchain holds its pseudonym. A small counter file keeps the total."""
import hmac, io, os, secrets, threading, time, zipfile

from server.errors import HttpError

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MODES = ("invite", "open")
# only these go into the download: nothing from the server, and nothing that could hold a key or token
CLIENT_FOLDERS = ("client", "common", "templates", "trainer", "extension/src", "extension/media")
CLIENT_FILES = ("scripts/setup_client.py", "requirements-client.txt", "USER_GUIDE.md", "STRUCTURE.md",
                "extension/package.json", "extension/package-lock.json", "extension/tsconfig.json")
ENDINGS = (".py", ".ts", ".json", ".jsonl", ".yaml", ".md", ".txt", ".svg", ".gitignore", ".gitkeep")
EXAMPLE_MODEL = ("local--signs-tiny", "local/signs-tiny", "0" * 39 + "1")


class Signup:
    def __init__(self, service, folder, mode="invite", max_users=50, per_hour=3, clock=time.time):
        assert mode in MODES
        self.service, self.mode, self.max_users, self.per_hour, self.clock = service, mode, max_users, per_hour, clock
        os.makedirs(folder, exist_ok=True)
        self.count_file = os.path.join(folder, "signups.txt")
        self.code_file = os.path.join(folder, "invite.txt")
        if mode == "invite" and not os.path.exists(self.code_file):
            with open(self.code_file, "x") as f:
                f.write(secrets.token_urlsafe(9))
        self.lock, self.tries, self._zip = threading.Lock(), {}, None

    def count(self):
        try:
            with open(self.count_file) as f:
                return int(f.read() or 0)
        except FileNotFoundError:
            return 0

    def register(self, code, who):
        """A new token. `who` is the caller's network address: tries are limited per address."""
        with self.lock:
            now = self.clock()
            recent = [t for t in self.tries.get(who, []) if now - t < 3600]
            if len(recent) >= self.per_hour:
                raise HttpError(429, "too many tries from your address. Try again in an hour.")
            self.tries[who] = recent + [now]                      # wrong codes count too, so they cannot be guessed
            if self.mode == "invite":
                with open(self.code_file) as f:
                    wanted = f.read().strip()
                if not isinstance(code, str) or not hmac.compare_digest(code.strip().encode(), wanted.encode()):
                    raise HttpError(403, "that invite code is not right")
            made = self.count()
            if made >= self.max_users:
                raise HttpError(403, "this server is not taking new accounts: it is full")
            token = secrets.token_urlsafe(24)
            self.service.add_user(token)
            with open(self.count_file, "w") as f:
                f.write(str(made + 1))
            return token

    def versions(self):
        """The exact software a user needs, so the server's replay can match theirs."""
        env = self.service.replay_env
        lines = []
        torch = env.get("torch") or ""
        if "+cu" in torch:
            lines.append(f"--extra-index-url https://download.pytorch.org/whl/{torch.split('+')[1]}")
        lines += [f"{name}=={env[name]}" for name in ("torch", "transformers", "peft", "safetensors") if env.get(name)]
        return "\n".join(lines) + "\n"

    def client_zip(self):
        if self._zip is None:
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
                def add(path, name):
                    z.write(path, f"verified-ft/{name}")
                for folder in CLIENT_FOLDERS:
                    for here, dirs, names in os.walk(os.path.join(ROOT, folder)):
                        dirs[:] = sorted(d for d in dirs if d not in ("__pycache__", "node_modules", ".vft"))
                        for n in sorted(names):
                            if n.endswith(ENDINGS) and "token" not in n.lower():
                                full = os.path.join(here, n)
                                add(full, os.path.relpath(full, ROOT).replace(os.sep, "/"))
                for name in CLIENT_FILES:
                    if os.path.isfile(os.path.join(ROOT, name)):
                        add(os.path.join(ROOT, name), name)
                for n in sorted(os.listdir(self.service.model_dir)):          # the small example base model
                    full = os.path.join(self.service.model_dir, n)
                    if os.path.isfile(full) and n.endswith((".json", ".safetensors", ".txt", ".model")):
                        add(full, f"models/signs-tiny/{n}")
                z.writestr("verified-ft/versions.txt", self.versions())
            self._zip = out.getvalue()
        return self._zip
