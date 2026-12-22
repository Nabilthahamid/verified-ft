"""The virtual caucuses (common/ccai.py): support, ballots, the decision rule, the candidate rules, the caucus keys,
and the unanimous rules contract they vote in. Synthetic votes are built here; the real CCAI files are checked only if
they were fetched (research/ccog_ccai_experiment/external/, not in git)."""
import os
import unittest

from eth_account import Account

from common import ccai
from common import govrecord as gr
from common.govrecord import GovRecord, advance
from tests import govtools as gt

REAL = os.path.join(gt.ROOT, "research", "ccog_ccai_experiment", "external", "ccai-source")


def data(spec):
    """spec: {statement id: ((agree, disagree, pass) in group 0, (...) in group 1)} -> the structure ccai.load returns."""
    statements, votes, n = {}, {}, 0
    for sid, groups in spec.items():
        pub = {}
        for g, (a, d, p) in enumerate(groups):
            pub[g] = a / (a + d + p) if a + d + p else 0.0
            for x, k in ((1, a), (-1, d), (0, p)):
                for _ in range(k):
                    votes[n] = {"group": g, "votes": {sid: x}}
                    n += 1
        statements[sid] = {"text": f"statement {sid}", "author_id": 0, "published": pub}
    return {"statements": statements, "votes": votes}


class Support(unittest.TestCase):
    def test_pass_counts_in_the_denominator_and_missing_does_not(self):
        rows = ccai.support(data({1: ((6, 2, 2), (3, 3, 4))}))
        g0, g1 = rows[0]["groups"][0], rows[0]["groups"][1]
        self.assertEqual((g0["agree"], g0["disagree"], g0["pass"], g0["valid_votes"]), (6, 2, 2, 10))
        self.assertAlmostEqual(g0["support"], 0.6)
        self.assertAlmostEqual(g0["support_nonpass"], 0.75)
        self.assertAlmostEqual(g1["support"], 0.3)
        self.assertAlmostEqual(rows[0]["gac"], 0.18)
        self.assertTrue(rows[0]["matches_published"])
        self.assertFalse(rows[0]["eligible"])              # fewer than 20 recorded votes per group

    def test_no_votes_gives_no_support(self):
        rows = ccai.support(data({1: ((0, 0, 0), (25, 0, 0))}))
        self.assertIsNone(rows[0]["groups"][0]["support"])
        self.assertIsNone(rows[0]["gac"])


class Ballots(unittest.TestCase):
    def r(self, a, d, p):
        return ccai.rates(a, d, p)

    def test_ballot_rule(self):
        self.assertEqual(ccai.ballot(self.r(15, 5, 0)), ccai.YES)
        self.assertEqual(ccai.ballot(self.r(5, 15, 0)), ccai.NO)
        self.assertEqual(ccai.ballot(self.r(10, 5, 5)), ccai.ABSTAIN_TIE)          # exactly 0.5
        self.assertEqual(ccai.ballot(self.r(19, 0, 0)), ccai.ABSTAIN_DATA)         # below 20 votes
        self.assertEqual(ccai.ballot(self.r(11, 4, 5)), ccai.YES)                  # pass lowers support, still > 0.5
        self.assertEqual(ccai.ballot(self.r(9, 4, 7)), ccai.NO)                    # 9/20 < 0.5 although agree > disagree

    def test_decision_rule(self):
        Y, N, A = ccai.YES, ccai.NO, ccai.ABSTAIN_DATA
        self.assertEqual(ccai.decision([Y, Y]), ccai.APPROVED)
        self.assertEqual(ccai.decision([Y, N]), ccai.REJECTED)
        self.assertEqual(ccai.decision([N, A]), ccai.REJECTED)
        self.assertEqual(ccai.decision([Y, A]), ccai.DEFERRED)
        self.assertEqual(ccai.decision([ccai.ABSTAIN_TIE, Y]), ccai.DEFERRED)
        with self.assertRaises(ValueError):
            ccai.decision([Y])


class Candidates(unittest.TestCase):
    def setUp(self):
        self.rows = ccai.support(data({
            1: ((30, 0, 0), (30, 0, 0)),     # high support in both: largest GAC
            2: ((28, 2, 0), (2, 28, 0)),     # split: YES / NO, gap 0.87
            3: ((29, 1, 0), (20, 10, 0)),    # both YES, gap 0.30
            4: ((25, 0, 0), (10, 0, 0)),     # too few votes in group 1
        }))

    def test_disagreement_needs_different_ballots(self):
        self.assertEqual(ccai.disagreement_candidate(self.rows)["comment_id"], 2)
        self.assertEqual(ccai.largest_gap(self.rows)["comment_id"], 2)
        rec = ccai.proposal_record(self.rows[1], {"source_commit": "c", "files": {}})
        self.assertEqual([b["ballot"] for b in rec["ballots"]], [ccai.YES, ccai.NO])
        self.assertEqual(rec["decision"], ccai.REJECTED)

    def test_deferred_and_rank(self):
        self.assertEqual(ccai.deferred_candidate(self.rows)["comment_id"], 4)
        self.assertEqual(ccai.gac_rank(self.rows, 1), 1)
        self.assertIsNone(ccai.gac_rank(self.rows, 4))

    def test_caucus_records_are_labelled_as_simulation(self):
        m = {"repository": "r", "source_commit": "c", "files": {}, "audit": {"participants_per_group": {0: 3, 1: 2}}}
        cs = ccai.caucuses(self.rows, m, "2026-01-01")
        self.assertEqual([c["caucus_id"] for c in cs], ["CVC-CCAI-A", "CVC-CCAI-B"])
        for c in cs:
            self.assertEqual(c["actor_type"], "VIRTUAL_GOVERNANCE_CAUCUS")
            self.assertIs(c["simulation"], True)
            self.assertTrue(c["profile_hash"].startswith("sha256:"))

    def test_caucus_keys_are_derived_and_distinct(self):
        master = os.urandom(32)
        a, b = ccai.caucus_key(master, "CVC-CCAI-A"), ccai.caucus_key(master, "CVC-CCAI-B")
        self.assertNotEqual(a, b)
        self.assertEqual(a, ccai.caucus_key(master, "CVC-CCAI-A"))
        self.assertNotEqual(a, ccai.caucus_key(os.urandom(32), "CVC-CCAI-A"))
        Account.from_key(a)                                  # a valid secp256k1 key


@unittest.skipUnless(os.path.isdir(REAL), "the CCAI source files were not fetched")
class RealData(unittest.TestCase):
    def test_recomputed_support_matches_the_published_columns(self):
        rows = ccai.support(ccai.load(REAL))
        self.assertTrue(all(r["matches_published"] for r in rows))
        by = {r["comment_id"]: r for r in rows}
        self.assertEqual(ccai.proposal_record(by[1], {"source_commit": "c", "files": {}})["decision"], ccai.APPROVED)


class Unanimous(unittest.TestCase):
    """The rules contract deployed with unanimous=True (two caucuses): one NO or one missing vote rejects."""

    def deploy(self, members):
        w3, _, ipfs, _ = gt.setup()
        keys = [Account.create() for _ in range(members)]
        fh, cid = gt.store(ipfs, gt.v1())
        g = GovRecord.deploy(w3, w3.eth.accounts[0], [k.address for k in keys], fh, cid, gt.DISC, gt.VOTE, gt.DELAY,
                             unanimous=True)
        return w3, g, ipfs, keys

    def run_vote(self, votes):
        w3, g, ipfs, keys = self.deploy(2)
        new = gt.amendment()
        fh, cid = gt.store(ipfs, new)
        k = keys[0]
        g.propose(1, fh, cid, k.address, gr.sign_propose(k.key, g.address, g.chain_id, g.nonce(k.address), 1, fh, cid))
        pid = g.proposal_count()
        advance(w3, gt.DISC + 1)
        for k, yes in zip(keys, votes):
            if yes is not None:
                g.vote(pid, yes, k.address, gr.sign_vote(k.key, g.address, g.chain_id, pid, yes, fh))
        advance(w3, gt.VOTE + 1)
        g.finish(pid)
        return g, pid

    def test_settings_report_the_rule(self):
        _, g, _, _ = self.deploy(2)
        self.assertTrue(g.settings()["unanimous"])

    def test_both_yes_passes(self):
        g, pid = self.run_vote([True, True])
        self.assertEqual(g.stage(pid), "approved_waiting")

    def test_one_no_rejects(self):
        g, pid = self.run_vote([True, False])
        self.assertEqual(g.stage(pid), "rejected")

    def test_an_abstention_rejects(self):
        g, pid = self.run_vote([True, None])
        self.assertEqual(g.stage(pid), "rejected")

    def test_one_member_is_allowed_only_when_unanimous(self):
        self.deploy(1)
        w3, _, ipfs, _ = gt.setup()
        fh, cid = gt.store(ipfs, gt.v1())
        with self.assertRaises(Exception):
            GovRecord.deploy(w3, w3.eth.accounts[0], [Account.create().address], fh, cid, 1, 1, 1)


if __name__ == "__main__":
    unittest.main()
