"""The server runs the same structure checks again (a user can write another client). A refusal before a run
exists writes nothing to the chain.   Run:  python -m unittest tests.test_structure_server -v"""
import json, os, unittest
import requests
from client import lock_rules
from tests.test_server import Base

TEMPLATE = os.path.join(os.path.dirname(__file__), "..", "templates", "vft-project-template")


class Structure(Base):
    def check(self, files, vft, tok=None):
        return requests.post(self.url + "/structure-check", headers=self.H(tok), json={"files": files, "vft": vft}, timeout=30)

    def template(self):
        files = lock_rules.scan(TEMPLATE)[0]
        with open(os.path.join(TEMPLATE, "vft.json")) as f:
            return files, f.read()

    def test_the_template_is_accepted(self):
        r = self.check(*self.template())
        self.assertEqual((r.status_code, r.json()["problems"]), (200, []))

    def test_a_broken_project_is_refused_and_nothing_is_recorded(self):
        before = len(self.rec.runs_of(self.svc.owner(self.tok)))
        files, vft = self.template()
        files["src/model.pt"] = 10
        del files["data/DATASET.md"]
        vft = json.loads(vft); vft["base_model"]["commit"] = "main"                      # a branch name, not a fixed commit
        r = self.check(files, json.dumps(vft))
        self.assertEqual({p["check"] for p in r.json()["problems"]}, {2, 3, 7})
        self.assertEqual(len(self.rec.runs_of(self.svc.owner(self.tok))), before)

    def test_the_client_and_the_server_use_one_file(self):
        import server.service
        self.assertIs(server.service.lock_rules, lock_rules)

    def test_only_known_users_may_ask(self):
        self.assertEqual(self.check({}, "{}", tok="nobody").status_code, 401)


if __name__ == "__main__":
    unittest.main()
