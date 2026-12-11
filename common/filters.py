"""The fixed filter menu. No user code runs anywhere: the user picks filters from this list and gives settings, the server (and the
user's PC, for a preview) applies them with this one trusted file. Works the same on Windows and Linux.

A spec is JSON:  {"filters": [{"type": "max_output_chars", "value": 500}, {"type": "drop_duplicates", "field": "instruction"}]}
All filters must pass for a row to be kept. The result is a sorted list of row numbers (the trainer's --rows).

Preview on your PC:  python -m common.filters data/fixed_dataset.jsonl spec.json
"""
import hashlib, json, sys

TEXT_FIELDS = ("instruction", "output")
MAX_FILTERS = 20


class FilterError(ValueError):
    """The spec or the dataset is not usable. The message is shown to the user."""


def _num(f, key, lo, hi, integer=False):
    v = f.get(key)
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi or (integer and int(v) != v):
        raise FilterError(f"{f['type']}: '{key}' must be a {'whole ' if integer else ''}number from {lo} to {hi}")
    return v


def _field(f, allowed=TEXT_FIELDS):
    if f.get("field") not in allowed:
        raise FilterError(f"{f['type']}: 'field' must be one of {', '.join(allowed)}")
    return f["field"]


def _text(f, key):
    v = f.get(key)
    if not isinstance(v, str) or not 1 <= len(v) <= 100:
        raise FilterError(f"{f['type']}: '{key}' must be text of 1 to 100 characters")
    return v


# name -> (checker of the settings, what it keeps)
MENU = {
    "min_output_chars":      "keep rows whose output has at least `value` characters",
    "max_output_chars":      "keep rows whose output has at most `value` characters",
    "min_instruction_chars": "keep rows whose instruction has at least `value` characters",
    "max_instruction_chars": "keep rows whose instruction has at most `value` characters",
    "drop_duplicates":       "keep the first row of each distinct `field` (instruction or output)",
    "ascii_ratio_min":       "keep rows where at least `value` (0 to 1) of the characters are plain ASCII (a rough language filter)",
    "must_contain":          "keep rows whose `field` contains `text` (ignoring case)",
    "must_not_contain":      "keep rows whose `field` does not contain `text` (ignoring case)",
    "label_in":              "keep rows whose output is one of `values` (for classification data)",
    "label_not_in":          "drop rows whose output is one of `values`",
    "keep_fraction":         "keep about `value` (0 to 1) of the rows, chosen by a hash of each row's content (the same rows every time)",
}


def validate_spec(spec):
    """Returns the cleaned spec, or raises FilterError."""
    if not isinstance(spec, dict) or not isinstance(spec.get("filters"), list):
        raise FilterError('the spec must look like {"filters": [...]}')
    if len(spec["filters"]) > MAX_FILTERS:
        raise FilterError(f"at most {MAX_FILTERS} filters")
    out = []
    for f in spec["filters"]:
        if not isinstance(f, dict) or f.get("type") not in MENU:
            raise FilterError(f"unknown filter; the menu is: {', '.join(MENU)}")
        t, c = f["type"], {"type": f["type"]}
        if t.endswith("_chars"):
            c["value"] = _num(f, "value", 0, 10_000_000, integer=True)
        elif t == "drop_duplicates":
            c["field"] = _field(f)
        elif t == "ascii_ratio_min" or t == "keep_fraction":
            c["value"] = _num(f, "value", 0, 1)
        elif t in ("must_contain", "must_not_contain"):
            c["field"], c["text"] = _field(f), _text(f, "text")
        else:                                                   # label_in, label_not_in
            v = f.get("values")
            if not isinstance(v, list) or not 1 <= len(v) <= 1000 or any(not isinstance(x, str) or len(x) > 100 for x in v):
                raise FilterError(f"{t}: 'values' must be a list of 1 to 1000 short texts")
            c["values"] = v
        out.append(c)
    return {"filters": out}


def select_rows(lines, spec):
    """lines: the dataset's lines (bytes or str, as the trainer reads them). Returns the sorted row numbers to keep."""
    spec = validate_spec(spec)
    rows = []
    for n, line in enumerate(lines):
        try:
            r = json.loads(line)
            if not isinstance(r, dict):
                raise ValueError
        except ValueError:
            raise FilterError(f"line {n + 1} of the dataset is not a JSON record")
        rows.append(r)
    kept, seen = [], {}
    for i, r in enumerate(rows):
        s = {k: r.get(k) if isinstance(r.get(k), str) else "" for k in TEXT_FIELDS}
        ok, claims = True, []
        for f in spec["filters"]:
            t = f["type"]
            if t == "min_output_chars": ok = len(s["output"]) >= f["value"]
            elif t == "max_output_chars": ok = len(s["output"]) <= f["value"]
            elif t == "min_instruction_chars": ok = len(s["instruction"]) >= f["value"]
            elif t == "max_instruction_chars": ok = len(s["instruction"]) <= f["value"]
            elif t == "ascii_ratio_min":
                text = s["instruction"] + s["output"]
                ok = bool(text) and sum(c.isascii() for c in text) / len(text) >= f["value"]
            elif t == "must_contain": ok = f["text"].lower() in s[f["field"]].lower()
            elif t == "must_not_contain": ok = f["text"].lower() not in s[f["field"]].lower()
            elif t == "label_in": ok = s["output"].strip() in f["values"]
            elif t == "label_not_in": ok = s["output"].strip() not in f["values"]
            elif t == "keep_fraction":
                h = int.from_bytes(hashlib.sha256(json.dumps(r, sort_keys=True).encode()).digest()[:8], "big")
                ok = h < f["value"] * 2**64
            elif t == "drop_duplicates":
                key = (id(f), s[f["field"]])
                ok = key not in seen
                claims.append(key)
            if not ok:
                break
        if ok:
            for key in claims:                             # a row claims its value only if every filter kept it
                seen[key] = i
            kept.append(i)
    return kept


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__ + "\nFilters:\n" + "\n".join(f"  {k:22} {v}" for k, v in MENU.items()))
        sys.exit(1)
    with open(sys.argv[1], "rb") as f:
        lines = f.read().splitlines()
    with open(sys.argv[2]) as f:
        ids = select_rows(lines, json.load(f))
    print(f"keeps {len(ids)} of {len(lines)} rows ({len(ids) / max(1, len(lines)):.1%})")
