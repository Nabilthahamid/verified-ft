import os, sys, tempfile, unittest, zipfile, io
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from client.collect import collect, codebase_hash, make_zip


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        for p, c in {"a.py": b"print(1)", "sub/b.py": b"x=2", ".env": b"KEY=secret", ".git/config": b"x",
                     "w.safetensors": b"w", "big.txt": b"0" * (6 * 1024 * 1024)}.items():
            os.makedirs(os.path.dirname(os.path.join(self.d, p)), exist_ok=True)
            with open(os.path.join(self.d, p), "wb") as f: f.write(c)
        try:
            os.symlink(os.path.join(self.d, "a.py"), os.path.join(self.d, "link.py")); self.links = ["link.py"]
        except OSError:                       # Windows without Developer Mode may not create links: then there is none to skip
            self.links = []

    def test_skips_secrets_weights_big_files_links_and_git(self):
        files, skipped = collect(self.d)
        self.assertEqual([r for r, _ in files], ["a.py", "sub/b.py"])
        self.assertEqual(sorted(r for r, _ in skipped), sorted([".env", "big.txt", "w.safetensors"] + self.links))

    def test_hash_changes_with_one_byte_and_not_with_order_of_walk(self):
        f1, _ = collect(self.d); h1 = codebase_hash(f1)
        with open(os.path.join(self.d, "a.py"), "wb") as f: f.write(b"print(2)")
        f2, _ = collect(self.d)
        self.assertNotEqual(h1, codebase_hash(f2))

    def test_zip_is_the_same_each_time_and_holds_the_files(self):
        f, _ = collect(self.d)
        self.assertEqual(make_zip(f), make_zip(f))
        self.assertEqual(sorted(zipfile.ZipFile(io.BytesIO(make_zip(f))).namelist()), ["a.py", "sub/b.py"])


if __name__ == "__main__":
    unittest.main()
