"""One-command setup of the client on a user's PC (Windows or Linux). No Docker, no admin rights.
  python scripts/setup_client.py                   # PyTorch for your GPU if one is found, otherwise CPU
  python scripts/setup_client.py --torch cpu       # force CPU
  python scripts/setup_client.py --torch cu130     # force a CUDA build (cu126, cu128, cu130 ...)
  python scripts/setup_client.py --install-extension   # also build the VS Code extension and copy it into your VS Code (needs Node.js)
It makes ./.venv, installs PyTorch and requirements-client.txt, checks the install, and prints the two paths to put in VS Code."""
import argparse, os, shutil, subprocess, sys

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


def install_extension(extensions=None):
    """Build the TypeScript extension and put it where VS Code looks for extensions."""
    source = os.path.join(ROOT, "extension")
    npm = shutil.which("npm")
    if not npm:
        sys.exit("Node.js is needed to build the extension (npm was not found).")
    for cmd in ((npm, "install", "--no-audit", "--no-fund"), (npm, "run", "compile")):
        print("+", " ".join(cmd), flush=True)
        subprocess.run(cmd, cwd=source, check=True)
    base = extensions or os.path.join(os.path.expanduser("~"), ".vscode", "extensions")
    dest = os.path.join(base, "verified-ft.verified-ft-0.1.0")
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest)
    shutil.copy(os.path.join(source, "package.json"), dest)
    for folder in ("out", "media"):
        shutil.copytree(os.path.join(source, folder), os.path.join(dest, folder))
    print("VS Code extension copied to", dest, "(restart VS Code)")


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
