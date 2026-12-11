"""The rules for vft.json (STRUCTURE.md section 4, checks 1, 2 and the dataset kind of check 4)."""
import json, re

COMMIT = re.compile(r"^[0-9a-f]{40}$")
REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]*/[A-Za-z0-9][A-Za-z0-9_.\-]*$")
REQUIRED = {"name": (), "base_model": ("hf_repo", "commit"), "method": (), "dataset": ("kind", "path"),
            "train": ("command",), "outputs": ("dir", "final")}


def parse(data):
    """The vft.json object, or None if the bytes are not a JSON object."""
    try:
        obj = json.loads(data.decode("utf-8-sig") if isinstance(data, bytes) else data)
    except (ValueError, UnicodeDecodeError):
        return None
    return obj if isinstance(obj, dict) else None


def check_fields(vft):
    """Check 1: schema 1 and every required field."""
    if vft is None:
        return ["vft.json is not a valid JSON object"]
    out = []
    if vft.get("schema") != 1:
        out.append('vft.json: "schema" must be 1')
    for key, subs in REQUIRED.items():
        value = vft.get(key)
        if value in (None, "", {}):
            out.append(f'vft.json: "{key}" is missing')
        elif subs:
            if not isinstance(value, dict):
                out.append(f'vft.json: "{key}" must be an object')
                continue
            out += [f'vft.json: "{key}.{s}" is missing' for s in subs if not isinstance(value.get(s), str) or not value.get(s)]
    outputs = vft.get("outputs")
    if isinstance(outputs, dict) and (outputs.get("dir") not in (None, "outputs") or outputs.get("final") not in (None, "outputs/final")):
        out.append('vft.json: "outputs" must be {"dir": "outputs", "final": "outputs/final"}')
    minutes = (vft.get("limits") or {}).get("max_minutes") if isinstance(vft.get("limits"), dict) else None
    if minutes is not None and (isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= 24 * 60):
        out.append('vft.json: "limits.max_minutes" must be a whole number from 1 to 1440')
    return out


def check_commits(vft):
    """Check 2: every commit is a full 40-character hash. A branch name or a tag is refused."""
    if not isinstance(vft, dict):
        return []
    out = []
    base = vft.get("base_model")
    if isinstance(base, dict):
        if isinstance(base.get("commit"), str) and not COMMIT.match(base["commit"]):
            out.append("base_model.commit must be a full 40-character commit hash, not a branch or tag")
        if isinstance(base.get("hf_repo"), str) and not REPO.match(base["hf_repo"]):
            out.append('base_model.hf_repo must look like "organisation/name"')
    dataset = vft.get("dataset")
    raw = dataset.get("raw") if isinstance(dataset, dict) else None
    if isinstance(raw, dict) and "hf_repo" in raw and not (isinstance(raw.get("commit"), str) and COMMIT.match(raw["commit"])):
        out.append("dataset.raw.commit must be a full 40-character commit hash, not a branch or tag")
    return out
