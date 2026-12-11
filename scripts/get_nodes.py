"""Download the two server programs, at fixed versions, into tools/ (not part of the repository).
Each download is checked against a fixed SHA-256 before it is unpacked.   python scripts/get_nodes.py"""
import hashlib, io, os, platform, sys, urllib.request, zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DOWNLOADS = {
    "kubo": ("https://github.com/ipfs/kubo/releases/download/v0.43.2/kubo_v0.43.2_windows-amd64.zip", "cca66dedb6bd80d5d6c7ca6b08e574f3a9c74a0f7057f8ddf18f2bb7b073f59f"),
    "foundry": ("https://github.com/foundry-rs/foundry/releases/download/v1.10.1/foundry_v1.10.1_win32_amd64.zip",
                "997c006ff3ba51f685886c1cb4d4a81eae3643b531ede0a1b84b312507f46d8e"),
}


def main():
    if sys.platform != "win32" or platform.machine().lower() not in ("amd64", "x86_64"):
        sys.exit("This script downloads the Windows 64-bit builds only.")
    for name, (url, want) in DOWNLOADS.items():
        print("downloading", url, flush=True)
        with urllib.request.urlopen(url, timeout=600) as r:
            data = r.read()
        got = hashlib.sha256(data).hexdigest()
        if got != want:
            sys.exit(f"{name}: the download does not match the expected SHA-256 ({got}). Nothing was unpacked.")
        zipfile.ZipFile(io.BytesIO(data)).extractall(os.path.join(ROOT, "tools", name))
        print(f"{name}: checksum ok, unpacked into tools/{name}")


if __name__ == "__main__":
    main()
