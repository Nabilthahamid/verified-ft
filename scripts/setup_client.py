"""One-command setup of the client on a user's PC (Windows or Linux). No Docker, no admin rights.
  python scripts/setup_client.py                   # PyTorch for your GPU if one is found, otherwise CPU
  python scripts/setup_client.py --torch cpu       # force CPU
  python scripts/setup_client.py --torch cu130     # force a CUDA build (cu126, cu128, cu130 ...)
  python scripts/setup_client.py --install-extension   # also build the VS Code extension and install it into your VS Code (needs Node.js)
It makes ./.venv, installs PyTorch and requirements-client.txt, checks the install, and prints the two paths to put in VS Code."""
import argparse, json, os, shutil, subprocess, sys, zipfile
from xml.sax.saxutils import escape

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def run(*cmd):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def has_gpu():
    try:
        return subprocess.run(["nvidia-smi", "-L"], capture_output=True, timeout=20).returncode == 0
    except Exception:
        return False


def cuda_tag():
    """The newest PyTorch CUDA tag the driver supports (from the CUDA version nvidia-smi prints)."""
    try:
        out = subprocess.run(["nvidia-smi"], capture_output=True, timeout=20).stdout.decode(errors="replace")
        v = out.split("CUDA Version:")[1].split()[0]
        major = int(v.split(".")[0])
        return "cu130" if major >= 13 else "cu128" if major >= 12 else "cu118"
    except Exception:
        return "cu128"


VSIX_MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">
  <Metadata>
    <Identity Language="en-US" Id="{name}" Version="{version}" Publisher="{publisher}"/>
    <DisplayName>{displayName}</DisplayName>
    <Description>{description}</Description>
    <Properties><Property Id="Microsoft.VisualStudio.Code.Engine" Value="{engine}"/></Properties>
  </Metadata>
  <Installation><InstallationTarget Id="Microsoft.VisualStudio.Code"/></Installation>
  <Dependencies/>
  <Assets><Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true"/></Assets>
</PackageManifest>
"""
CONTENT_TYPES = """<?xml version="1.0" encoding="utf-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension=".json" ContentType="application/json"/><Default Extension=".js" ContentType="application/javascript"/>
  <Default Extension=".svg" ContentType="image/svg+xml"/><Default Extension=".vsixmanifest" ContentType="text/xml"/>
</Types>
"""


def make_vsix(source, path):
    """A .vsix is a zip: two small XML files and the extension's own files."""
    with open(os.path.join(source, "package.json"), encoding="utf-8") as f:
        p = json.load(f)
    fields = {k: escape(p[k], {'"': "&quot;"}) for k in ("name", "version", "publisher", "displayName", "description")}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("extension.vsixmanifest", VSIX_MANIFEST.format(engine=p["engines"]["vscode"], **fields))
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.write(os.path.join(source, "package.json"), "extension/package.json")
        for folder in ("out", "media"):
            for name in sorted(os.listdir(os.path.join(source, folder))):
                z.write(os.path.join(source, folder, name), f"extension/{folder}/{name}")


def install_extension():
    """Build the TypeScript extension and let VS Code install it. Copying the files by hand is not enough:
    VS Code keeps using the description of the version it installed before."""
    source = os.path.join(ROOT, "extension")
    npm = shutil.which("npm")
    if not npm:
        sys.exit("Node.js is needed to build the extension (npm was not found).")
    for cmd in ((npm, "install", "--no-audit", "--no-fund"), (npm, "run", "compile")):
        print("+", " ".join(cmd), flush=True)
        subprocess.run(cmd, cwd=source, check=True)
    vsix = os.path.join(source, "verified-ft.vsix")
    make_vsix(source, vsix)
    code = shutil.which("code")
    if not code:
        sys.exit(f"VS Code's 'code' command was not found. In VS Code run 'Extensions: Install from VSIX...' and pick {vsix}")
    run(code, "--install-extension", vsix, "--force")
    print("Extension installed. In VS Code run 'Developer: Reload Window'.")


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--torch", default="auto", help="auto, cpu, or a CUDA tag such as cu128")
    a.add_argument("--install-extension", action="store_true")
    a = a.parse_args()
    if sys.version_info < (3, 11):
        sys.exit("Python 3.11 or newer is needed.")
    venv = os.path.join(ROOT, ".venv")
    if not os.path.isdir(venv):
        run(sys.executable, "-m", "venv", venv)
    py = os.path.join(venv, "Scripts" if os.name == "nt" else "bin", "python" + (".exe" if os.name == "nt" else ""))
    run(py, "-m", "pip", "install", "--upgrade", "pip")
    tag = a.torch if a.torch != "auto" else (cuda_tag() if has_gpu() else "cpu")
    print(f"PyTorch build: {tag}", flush=True)
    run(py, "-m", "pip", "install", "torch", "--index-url", f"https://download.pytorch.org/whl/{tag}")
    run(py, "-m", "pip", "install", "-r", os.path.join(ROOT, "requirements-client.txt"))
    run(py, "-c", "import torch, transformers, peft, safetensors, requests; print('torch', torch.__version__, 'cuda available:', torch.cuda.is_available())")
    if a.install_extension:
        install_extension()
    print("\nDone. In VS Code settings (search 'Verified Fine-Tuning') set:")
    print("  verifiedFt.pythonPath =", py)
    print("  verifiedFt.clientPath =", ROOT)
    print('Then press Ctrl+Shift+P and run "Verified FT: Set server and token".')


if __name__ == "__main__":
    main()
