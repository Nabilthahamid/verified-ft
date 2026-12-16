"""The invite tree on its own.   Run:  python -m unittest tests.test_invites -v"""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from server.errors import HttpError
from server.invites import DAY, InviteBook, TreeError


class InviteTests(unittest.TestCase):
    def setUp(self):
        self.now = 1_800_000_000
        self.dir = tempfile.mkdtemp()
        self.book = self.open()

    def open(self):
        return InviteBook(self.dir, clock=lambda: self.now)

    def join(self, name, by=None):
        return self.book.redeem(self.book.make_code(name, by=by), lambda: f"owner-{name}")

    def test_one_code_every_six_months(self):
        a = self.join("a")
        self.assertRaises(HttpError, self.book.make_code, "b", by=a)          # too new
        self.now += 182 * DAY
        self.book.make_code("b", by=a)
        self.assertRaises(HttpError, self.book.make_code, "c", by=a)
        self.now += 182 * DAY
        self.book.make_code("c", by=a)

    def test_a_code_is_single_use_expires_and_is_not_used_up_by_a_failure(self):
        code = self.book.make_code("a")

        def fail():
            raise RuntimeError("chain is down")
        self.assertRaises(RuntimeError, self.book.redeem, code, fail)
        self.book.redeem(code, lambda: "owner-a")
        self.assertRaises(HttpError, self.book.redeem, code, lambda: "owner-z")
        late = self.book.make_code("b")
        self.now += 31 * DAY
        self.assertRaises(HttpError, self.book.redeem, late, lambda: "owner-b")

    def test_block_freeze_and_undo(self):
        a = self.join("a")
        self.now += 182 * DAY
        b = self.join("b", by=a)
        self.now += 182 * DAY
        c = self.join("c", by=b)
        self.assertEqual(self.book.below(a), [b, c])
        self.assertEqual(self.book.block(b, "misuse", freeze_inviter=True), [b])
        self.assertRaises(HttpError, self.book.check, "owner-b")
        self.book.check("owner-c")                                           # not blocked unless asked
        self.assertRaises(HttpError, self.book.make_code, "d", by=a)
        self.book.unblock(b)
        self.book.check("owner-b")
        self.book.make_code("d", by=a)
        self.assertEqual(self.book.block(a, "x", with_invited=True), [a, b, c])

    def test_blocking_cancels_the_unused_code(self):
        a = self.join("a")
        self.now += 182 * DAY
        code = self.book.make_code("b", by=a)
        self.book.block(a, "misuse")
        self.assertRaises(HttpError, self.book.redeem, code, lambda: "owner-b")

    def test_the_record_survives_a_restart_and_shows_edits(self):
        other = self.open()                                                  # as the operator's tool beside the server
        a = self.join("a")
        other.block(a, "misuse")
        self.assertRaises(HttpError, self.book.check, "owner-a")
        self.assertIn("BLOCKED: misuse", self.open().tree())
        with open(self.book.path, "rb") as f:
            data = f.read()
        with open(self.book.path, "wb") as f:
            f.write(data.replace(b"misuse", b"nothing"))
        self.assertRaises(TreeError, self.open)


if __name__ == "__main__":
    unittest.main()
