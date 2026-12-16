"""Public sign-up and the client download.   Run:  python -m unittest tests.test_signup -v"""
import io, os, subprocess, sys, tempfile, threading, time, unittest, zipfile
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, ROOT)
import requests
import uvicorn
from server.app import create_app
from server.signup import Signup
from tests.test_server import Base


class SignupTests(Base):
    def site(self, mode="invite", **options):
        """A second web server on the same service, with sign-up as given. Returns (url, signup)."""
        signup = Signup(self.svc, tempfile.mkdtemp(dir=self.root), mode, **options) if mode else None
        server = uvicorn.Server(uvicorn.Config(create_app(self.svc, background=False, signup=signup),
                                               host="127.0.0.1", port=0, lifespan="off", log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.05)
        self.addCleanup(lambda: (setattr(server, "should_exit", True), thread.join(timeout=10)))
        return f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}", signup

    def register(self, url, code="", who=None):
        return requests.post(f"{url}/register", json={"code": code}, headers={"x-forwarded-for": who} if who else {}, timeout=60)

    def code_of(self, signup, name="Rahim"):
        return signup.book.make_code(name)

    def test_a_code_works_once(self):
        url, signup = self.site()
        code = self.code_of(signup)
        self.assertEqual(self.register(url, code, who="10.1.1.1").status_code, 200)
        self.assertEqual(self.register(url, code, who="10.1.1.2").status_code, 403)
        self.assertEqual(signup.count(), 1)

    def test_a_blocked_account_is_shut_out(self):
        url, signup = self.site()
        token = self.register(url, self.code_of(signup)).json()["token"]
        mine = {"Authorization": f"Bearer {token}"}
        run = requests.post(f"{url}/runs", headers=mine, timeout=60).json()["run_id"]
        ident = requests.get(f"{url}/account/info", headers=mine, timeout=60).json()["id"]
        self.assertEqual(requests.post(f"{url}/account/invite", headers=mine, json={"for": "x"}, timeout=60).status_code, 429)
        signup.book.block(ident, "misuse")
        for path in ("/runs", f"/runs/{run}", "/account/info"):
            r = requests.get(url + path, headers=mine, timeout=60)
            self.assertEqual(r.status_code, 403, path)
            self.assertIn("misuse", r.json()["detail"])

    def test_closed_unless_turned_on(self):
        url, _ = self.site(None)
        self.assertEqual(requests.get(f"{url}/signup-info", timeout=30).json()["mode"], "off")
        self.assertEqual(self.register(url).status_code, 403)
        self.assertEqual(requests.get(f"{url}/download/verified-ft-client.zip", timeout=30).status_code, 404)

    def test_with_the_invite_code_a_new_user_can_use_the_server(self):
        url, signup = self.site()
        r = self.register(url, self.code_of(signup))
        self.assertEqual(r.status_code, 200, r.text)
        mine = {"Authorization": f"Bearer {r.json()['token']}"}
        self.assertEqual(requests.get(f"{url}/runs", headers=mine, timeout=60).json(), [])
        self.assertEqual(requests.post(f"{url}/runs", headers=mine, timeout=60).status_code, 200)
        self.assertEqual(signup.count(), 1)

    def test_a_wrong_code_makes_no_account(self):
        url, signup = self.site()
        for bad in ("", "guess", None, 5):
            with self.subTest(bad=bad):
                self.assertIn(self.register(url, bad, who=f"10.0.0.{len(str(bad))}").status_code, (403, 429))
        self.assertEqual(signup.count(), 0)

    def test_new_users_cannot_see_each_other(self):
        url, signup = self.site("open")
        a, b = (self.register(url, who=w).json()["token"] for w in ("10.0.0.1", "10.0.0.2"))
        run = requests.post(f"{url}/runs", headers={"Authorization": f"Bearer {a}"}, timeout=60).json()["run_id"]
        self.assertEqual(requests.get(f"{url}/runs/{run}", headers={"Authorization": f"Bearer {b}"}, timeout=60).status_code, 404)

    def test_tries_are_limited_for_each_address(self):
        url, signup = self.site(per_hour=3)
        codes = [self.register(url, "wrong", who="10.9.9.9").status_code for _ in range(4)]
        self.assertEqual(codes, [403, 403, 403, 429])
        self.assertEqual(self.register(url, self.code_of(signup), who="10.9.9.9").status_code, 429)     # even with the code
        self.assertEqual(self.register(url, self.code_of(signup), who="10.8.8.8").status_code, 200)

    def test_the_number_of_accounts_is_limited(self):
        url, _ = self.site("open", max_users=1)
        self.assertEqual(self.register(url, who="10.0.1.1").status_code, 200)
        r = self.register(url, who="10.0.1.2")
        self.assertEqual(r.status_code, 403)
        self.assertIn("full", r.json()["detail"])

    def test_the_pages_are_there(self):
        url, _ = self.site()
        for page in ("/", "/how", "/start", "/rules", "/register"):
            r = requests.get(url + page, timeout=30)
            self.assertEqual(r.status_code, 200, page)
            self.assertNotIn("tamper-proof", r.text.lower())
            self.assertNotIn("decentralized", r.text.lower())

    def test_the_download_works_on_its_own_and_holds_no_secrets(self):
        url, signup = self.site()
        r = requests.get(f"{url}/download/verified-ft-client.zip", timeout=120)
        self.assertEqual(r.status_code, 200)
        z = zipfile.ZipFile(io.BytesIO(r.content))
        names = z.namelist()
        for wanted in ("client/cli.py", "common/connection.py", "scripts/setup_client.py", "extension/package.json",
                       "extension/src/extension.ts", "templates/vft-project-template/vft.json", "versions.txt", "models/signs-tiny/config.json"):
            self.assertIn(f"verified-ft/{wanted}", names)
        for n in names:
            self.assertFalse(n.startswith(("verified-ft/server/", "verified-ft/tests/", "verified-ft/chain/")), n)
            self.assertFalse(n.endswith((".key", ".pem", ".crt")) or ("token" in n.lower() and n.endswith(".txt")) or "invite" in n, n)
        folder = tempfile.mkdtemp(dir=self.root)
        z.extractall(folder)
        here = os.path.join(folder, "verified-ft")
        check = subprocess.run([sys.executable, "-W", "ignore", "-m", "client.cli", "--project",
                                os.path.join(here, "templates", "vft-project-template"), "--list-only"],
                               cwd=here, capture_output=True, text=True, timeout=120)
        self.assertIn('"problems": []', check.stdout, check.stderr)


if __name__ == "__main__":
    unittest.main()
