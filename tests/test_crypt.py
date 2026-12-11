import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from cryptography.exceptions import InvalidTag
from common.crypt import new_key, encrypt, decrypt, wrap_run_key, unwrap_run_key, master_key_from_env


class T(unittest.TestCase):
    def test_round_trip(self):
        k = new_key(); blob = encrypt(k, b"adapter bytes", "run1", "adapter")
        self.assertEqual(decrypt(k, blob, "run1", "adapter"), b"adapter bytes")
        self.assertNotIn(b"adapter bytes", blob)

    def test_changed_blob_is_refused(self):
        k = new_key(); blob = bytearray(encrypt(k, b"data", "run1", "x")); blob[20] ^= 1
        with self.assertRaises(InvalidTag): decrypt(k, bytes(blob), "run1", "x")

    def test_wrong_key_or_label_is_refused(self):
        k = new_key(); blob = encrypt(k, b"data", "run1", "x")
        with self.assertRaises(InvalidTag): decrypt(new_key(), blob, "run1", "x")
        with self.assertRaises(InvalidTag): decrypt(k, blob, "run2", "x")      # moved to another run

    def test_wrapped_run_key_round_trip_and_wrong_master_is_refused(self):
        master, run_key = new_key(), new_key()
        wrapped = wrap_run_key(master, run_key, "run1")
        self.assertEqual(unwrap_run_key(master, wrapped, "run1"), run_key); self.assertNotIn(run_key, wrapped)
        with self.assertRaises(InvalidTag): unwrap_run_key(new_key(), wrapped, "run1")
        with self.assertRaises(InvalidTag): unwrap_run_key(master, wrapped, "run2")

    def test_master_key_comes_from_the_environment_and_must_be_32_bytes(self):
        os.environ["VFT_TEST_KEY"] = new_key().hex(); self.assertEqual(len(master_key_from_env("VFT_TEST_KEY")), 32)
        os.environ["VFT_TEST_KEY"] = "abcd"
        with self.assertRaises(ValueError): master_key_from_env("VFT_TEST_KEY")
        del os.environ["VFT_TEST_KEY"]


if __name__ == "__main__":
    unittest.main(verbosity=2)
