"""How a locked project is packed, unpacked and started. The user's PC and the server's replay both use THIS file,
so both prepare the folder the same way and run the same commands with the same variables. Standard library only."""
import hashlib, io, os, shlex, zipfile

RAW, PROCESSED = "data/raw/", "data/processed/"
RESULT_ENDINGS = (".safetensors", ".json", ".jsonl")
RAW_CHECKED, BY_LOCKED_CODE, UNVERIFIED = "raw_checked", "processed_by_locked_code", "processed_unverified"
RESUME_OPTIONS = {"--resume", "--resume_from_checkpoint", "--resume-from-checkpoint", "--resume_from", "--resume-from"}
MANY_GPU_OPTIONS = {"--nproc_per_node", "--nproc-per-node", "--num_processes", "--num-processes", "--multi_gpu", "--multi-gpu",
                    "--distributed", "--deepspeed"}


class BadArchive(Exception):
    pass


def pack(files):
    """A zip of {relative path: bytes}. Same files, same bytes."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in sorted(files):
            z.writestr(zipfile.ZipInfo(rel, (1980, 1, 1, 0, 0, 0)), files[rel], zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def unpack(blob, max_total=300 << 20, max_files=20_000):
    """{relative path: bytes} from an uploaded zip. Refuses anything that could land outside the folder."""
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
        infos = z.infolist()
    except (zipfile.BadZipFile, OSError):
        raise BadArchive("the upload is not a zip file")
    if len(infos) > max_files or sum(i.file_size for i in infos) > max_total:
        raise BadArchive("the project is too large")
    out = {}
    for i in infos:
        name = i.orig_filename
        parts = name.split("/")
        if "\\" in name or ":" in name or "\0" in name or any(p in ("", ".", "..") for p in parts):
            raise BadArchive(f"bad file name in the zip: {name!r}")
        if name.lower() in (n.lower() for n in out):
            raise BadArchive(f"the same file twice: {name!r}")
        out[name] = z.read(i)
    return out


def has_raw(files):
    return any(f.startswith(RAW) and not f.endswith("/.gitkeep") for f in files)


def makes_data(vft, files):
    """True when prep will build data/processed/ from locked raw data."""
    return bool(isinstance(vft.get("prep"), dict) and vft["prep"].get("command")) and has_raw(files)


def materialize(files, vft, dest):
    """Write a private copy of the project. When prep makes the processed data, the uploaded processed files are
    left out: training then reads only what the locked code made from the locked raw data."""
    fresh = makes_data(vft, files)
    for rel, data in files.items():
        if fresh and rel.startswith(PROCESSED) and not rel.endswith("/.gitkeep"):
            continue
        full = os.path.join(dest, *rel.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)
    for folder in write_folders(dest):
        os.makedirs(folder, exist_ok=True)


def write_folders(project):
    """The only folders the training may change."""
    return [os.path.join(project, "outputs"), os.path.join(project, "data", "processed")]


def steps(vft):
    """[(name, arguments after "python")], prep first. The commands have passed lock_rules already."""
    out = []
    for name in ("prep", "train"):
        block = vft.get(name)
        if isinstance(block, dict) and block.get("command"):
            out.append((name, shlex.split(block["command"])[1:]))
    return out


def not_supported(vft):
    """Corner cases 3 and 4: resuming and training on several GPUs cannot be replayed. Returns why, or None.
    (A checkpoint to resume from cannot be smuggled in either: weight files are not allowed in the project and
    outputs/ must be empty.)"""
    for name, args in steps(vft):
        options = {a.split("=", 1)[0] for a in args}
        if options & RESUME_OPTIONS:
            return f"resume: {name}.command asks to resume from a checkpoint; every run starts from the beginning"
        if options & MANY_GPU_OPTIONS:
            return f"multi-gpu: {name}.command asks for several GPUs or processes; only one GPU is supported"
    return None


def train_env(seed, project, model_dir):
    return {"VFT_SEED": seed, "VFT_OUTPUT_DIR": os.path.join(project, "outputs"), "VFT_BASE_MODEL": model_dir,
            "CUDA_VISIBLE_DEVICES": "0"}                                  # one GPU, on the user's PC and in the replay


def max_seconds(vft):
    limits = vft.get("limits")
    return 60 * (limits.get("max_minutes", 120) if isinstance(limits, dict) else 120)


def result_files(outputs_dir):
    """{path inside outputs/: full path} of everything that may be uploaded."""
    out = {}
    for dirpath, _, names in os.walk(outputs_dir, followlinks=False):
        for n in sorted(names):
            full = os.path.join(dirpath, n)
            if n.endswith(RESULT_ENDINGS) and not os.path.islink(full):
                out[os.path.relpath(full, outputs_dir).replace(os.sep, "/")] = full
    return out


def dataset_label(vft, files, public_check=None):
    """The raw_checked dataset label. public_check(repo, commit, {sha256 of each raw file}) -> True if all are in that public dataset."""
    dataset = vft.get("dataset") if isinstance(vft.get("dataset"), dict) else {}
    raw = dataset.get("raw") if isinstance(dataset.get("raw"), dict) else {}
    used = makes_data(vft, files)
    if used and raw.get("hf_repo") and public_check:
        hashes = {hashlib.sha256(d).hexdigest() for f, d in files.items() if f.startswith(RAW) and not f.endswith("/.gitkeep")}
        if public_check(raw["hf_repo"], raw.get("commit"), hashes):
            return RAW_CHECKED
    return BY_LOCKED_CODE if used else UNVERIFIED


def tree_hash(files, prefix="data/"):
    h = hashlib.sha256()
    for rel in sorted(files):
        if rel.startswith(prefix):
            h.update(f"{rel}|{hashlib.sha256(files[rel]).hexdigest()}\n".encode())
    return h.hexdigest()
