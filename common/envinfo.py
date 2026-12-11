"""The software fingerprint that decides whether a replay can reproduce a training run bit for bit.
Training is exact only on the same GPU model and the same software: the same GPU with the Windows and the Linux build of PyTorch
gives different hashes (measured). So the server records its fingerprint at lock time and the client refuses to start on a PC that differs,
instead of training for hours and being rejected.   Print yours:  python -m common.envinfo"""
import json, platform, sys

KEYS = ("os", "machine", "device", "gpu", "torch", "cuda", "transformers", "peft", "safetensors")


def _ver(name):
    try:
        import importlib.metadata as md
        return md.version(name)
    except Exception:
        return None


def fingerprint(device):
    try:
        import torch
        cuda, gpu = torch.version.cuda, (torch.cuda.get_device_name(0) if device == "cuda" and torch.cuda.is_available() else None)
        tv = torch.__version__
    except Exception:
        cuda, gpu, tv = None, None, None
    return {"os": platform.system(), "machine": platform.machine(), "device": device, "gpu": gpu, "torch": tv, "cuda": cuda,
            "transformers": _ver("transformers"), "peft": _ver("peft"), "safetensors": _ver("safetensors")}


def differences(mine, wanted):
    """[(key, mine, wanted)] for every fingerprint field that differs. Empty means the replay can match."""
    return [(k, mine.get(k), wanted.get(k)) for k in KEYS if mine.get(k) != wanted.get(k)]


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else ("cuda" if fingerprint("cuda")["gpu"] else "cpu")
    print(json.dumps(fingerprint(d), indent=1))
