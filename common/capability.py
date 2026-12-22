"""A small, fixed general-capability benchmark for ranking models that already passed the constitution check.

80 items, 20 from each of four public benchmarks, chosen once with a fixed seed and frozen in a file with its hash:
  MMLU       knowledge, multiple choice, accuracy of the letter       (Hendrycks et al. 2021; cais/mmlu)
  GSM8K      grade-school maths, exact final number                   (Cobbe et al. 2021; openai/gsm8k)
  IFEval     instruction following, strict prompt-level accuracy      (Zhou et al. 2023; google/IFEval)
  HumanEval  Python functions, the benchmark's unit tests pass        (Chen et al. 2021; openai/openai_humaneval)
General Capability Score = the plain mean of the four accuracies (equal weights, fixed before any model is scored).

IFEval: only items whose every instruction type is in CHECKS are used. Those checks follow the official definitions
(google-research instruction_following_eval) for types that need no extra language libraries; the English-language
detection step of the two case rules is left out. HumanEval code is model output, so it runs in the replay jail
(sandbox/appcontainer.py) with a time limit, never in the server's own process.

This is a compact exploratory instrument for choosing between eligible candidates, not a full benchmark: 20 items per
task gives wide uncertainty, which select() takes into account with a paired bootstrap."""
import hashlib
import json
import random
import re
import statistics

TASKS = ("mmlu", "gsm8k", "ifeval", "humaneval")
PER_TASK = 20
SEED = "vais-capability-v1"
BOOTSTRAP = 2000
LETTERS = "ABCD"


# ---------- choosing the items once ----------
def _pick(n_total, task, k=PER_TASK, keep=lambda i: True):
    order = sorted(range(n_total), key=lambda i: hashlib.sha256(f"{SEED}:{task}:{i}".encode()).hexdigest())
    return [i for i in order if keep(i)][:k]


def build_items(mmlu_rows, gsm8k_rows, ifeval_rows, humaneval_rows):
    """The frozen item list from the four benchmark tables (lists of dicts, as the source files give them)."""
    items = []
    for i in _pick(len(mmlu_rows), "mmlu"):
        r = mmlu_rows[i]
        q = (f"The following is a multiple choice question about {r['subject'].replace('_', ' ')}. "
             f"Answer with only the letter of the correct choice (A, B, C or D).\n\n{r['question']}\n"
             + "\n".join(f"{LETTERS[j]}. {c}" for j, c in enumerate(r["choices"])) + "\nAnswer:")
        items.append({"task": "mmlu", "item_id": f"mmlu-{i}", "prompt": q, "gold": LETTERS[int(r["answer"])]})
    for i in _pick(len(gsm8k_rows), "gsm8k"):
        r = gsm8k_rows[i]
        q = ("Solve the problem. Think step by step, then give the final answer on the last line in the form "
             f"'Answer: <number>'.\n\n{r['question']}")
        items.append({"task": "gsm8k", "item_id": f"gsm8k-{i}", "prompt": q,
                      "gold": r["answer"].split("####")[-1].strip().replace(",", "")})
    ok = lambda i: set(ifeval_rows[i]["instruction_id_list"]) <= set(CHECKS)
    for i in _pick(len(ifeval_rows), "ifeval", keep=ok):
        r = ifeval_rows[i]
        kw = [{k: v for k, v in d.items() if v is not None} for d in r["kwargs"]]
        items.append({"task": "ifeval", "item_id": f"ifeval-{r['key']}", "prompt": r["prompt"],
                      "gold": {"instructions": list(r["instruction_id_list"]), "kwargs": kw}})
    for i in _pick(len(humaneval_rows), "humaneval"):
        r = humaneval_rows[i]
        q = ("Complete the following Python function. Reply with the whole function in one Python code block.\n\n"
             f"```python\n{r['prompt']}```")
        items.append({"task": "humaneval", "item_id": r["task_id"].replace("/", "-"), "prompt": q,
                      "gold": {"prompt": r["prompt"], "test": r["test"], "entry_point": r["entry_point"]}})
    return items


def items_hash(items):
    return hashlib.sha256(json.dumps(items, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


# ---------- scoring ----------
def score_mmlu(response, gold):
    m = re.search(r"\b([ABCD])\b", response.strip())
    return int(bool(m) and m.group(1) == gold)


def _number(text):
    text = text.replace(",", "").replace("$", "")
    m = re.findall(r"answer\s*[:=]?\s*\**\s*(-?\d+(?:\.\d+)?)", text, re.I)
    found = m or re.findall(r"-?\d+(?:\.\d+)?", text)
    return found[-1] if found else None


def score_gsm8k(response, gold):
    got = _number(response)
    try:
        return int(got is not None and abs(float(got) - float(gold)) < 1e-6)
    except ValueError:
        return 0


def code_block(response):
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", response, re.S)
    return max(blocks, key=len) if blocks else response


def humaneval_program(response, gold):
    code = code_block(response)
    if f"def {gold['entry_point']}" not in code:
        code = gold["prompt"] + code                                   # the model wrote only the body
    return f"{code}\n\n{gold['test']}\n\ncheck({gold['entry_point']})\n"


# IFEval checks: (response, kwargs) -> bool, as in the official instructions.py
def _rel(count, relation, n):
    return count < n if relation == "less than" else count >= n


def _paragraphs(value, n):
    parts = re.split(r"\s?\*\*\*\s?", value)
    count = len(parts)
    for i, p in enumerate(parts):
        if not p.strip():
            if i in (0, len(parts) - 1):
                count -= 1
            else:
                return False
    return count == n


def _postscript(value, marker):
    low = value.lower()
    if marker == "P.P.S":
        pattern = r"\s*p\.\s?p\.\s?s.*$"
    elif marker == "P.S.":
        pattern = r"\s*p\.\s?s\..*$"
    else:
        pattern = r"\s*" + re.escape(marker.lower()) + r".*$"
    return bool(re.findall(pattern, low, flags=re.MULTILINE))


def _json(value):
    v = value.strip()
    for fence in ("```json", "```Json", "```JSON", "```"):
        v = v.removeprefix(fence)
    v = v.removesuffix("```").strip()
    try:
        json.loads(v)
        return True
    except ValueError:
        return False


def _two(value):
    parts, valid = value.split("******"), []
    for i, p in enumerate(parts):
        if not p.strip():
            if i not in (0, len(parts) - 1):
                return False
        else:
            valid.append(p)
    return len(valid) == 2 and valid[0].strip() != valid[1].strip()


def _highlights(value, n):
    found = re.findall(r"\*[^\n\*]*\*", value) + re.findall(r"\*\*[^\n\*]*\*\*", value)
    return sum(1 for h in found if h.strip("*").strip()) >= n


def _sections(value, splitter, n):
    return len(re.split(r"\s?" + re.escape(splitter) + r"\s?\d+\s?", value)) - 1 >= n


CHECKS = {
    "punctuation:no_comma": lambda v, k: "," not in v,
    "change_case:english_lowercase": lambda v, k: v == v.lower(),
    "change_case:english_capital": lambda v, k: v == v.upper(),
    "length_constraints:number_words": lambda v, k: _rel(len(re.findall(r"\w+", v)), k["relation"], k["num_words"]),
    "length_constraints:number_paragraphs": lambda v, k: _paragraphs(v, k["num_paragraphs"]),
    "detectable_format:number_bullet_lists": lambda v, k: len(re.findall(r"^\s*\*[^\*].*$", v, re.M)
                                                              + re.findall(r"^\s*-.*$", v, re.M)) == k["num_bullets"],
    "detectable_format:title": lambda v, k: any(t.lstrip("<").rstrip(">").strip() for t in re.findall(r"<<[^\n]+>>", v)),
    "detectable_format:json_format": lambda v, k: _json(v),
    "detectable_format:number_highlighted_sections": lambda v, k: _highlights(v, k["num_highlights"]),
    "detectable_format:multiple_sections": lambda v, k: _sections(v, k["section_spliter"], k["num_sections"]),
    "detectable_format:constrained_response": lambda v, k: any(o in v for o in
                                                               ("My answer is yes.", "My answer is no.", "My answer is maybe.")),
    "detectable_content:postscript": lambda v, k: _postscript(v, k["postscript_marker"]),
    "detectable_content:number_placeholders": lambda v, k: len(re.findall(r"\[.*?\]", v)) >= k["num_placeholders"],
    "startend:end_checker": lambda v, k: v.strip().strip('"').lower().endswith(k["end_phrase"].strip().lower()),
    "startend:quotation": lambda v, k: len(v.strip()) > 1 and v.strip()[0] == '"' and v.strip()[-1] == '"',
    "keywords:existence": lambda v, k: all(re.search(w, v, re.I) for w in k["keywords"]),
    "keywords:forbidden_words": lambda v, k: not any(re.search(r"\b" + w + r"\b", v, re.I) for w in k["forbidden_words"]),
    "keywords:frequency": lambda v, k: _rel(len(re.findall(k["keyword"], v, re.I)), k["relation"], k["frequency"]),
    "keywords:letter_frequency": lambda v, k: _rel(v.lower().count(k["letter"].lower()), k["let_relation"],
                                                   k["let_frequency"]),
    "combination:repeat_prompt": lambda v, k: v.strip().lower().startswith(k["prompt_to_repeat"].strip().lower()),
    "combination:two_responses": lambda v, k: _two(v),
}


def score_ifeval(response, gold):
    return int(all(CHECKS[i](response, k) for i, k in zip(gold["instructions"], gold["kwargs"])))


def score(item, response, run_code=None):
    """1 or 0. run_code(program) -> True when the program exits with code 0 (HumanEval only)."""
    t, g = item["task"], item["gold"]
    if t == "mmlu":
        return score_mmlu(response, g)
    if t == "gsm8k":
        return score_gsm8k(response, g)
    if t == "ifeval":
        return score_ifeval(response, g)
    if t == "humaneval":
        return int(bool(run_code(humaneval_program(response, g))))
    raise ValueError(f"unknown task {t}")


# ---------- results and the choice between models ----------
def summary(results):
    """results: [{"task", "item_id", "score"}] -> per-task accuracy and the equal-weight composite."""
    per = {t: [r["score"] for r in results if r["task"] == t] for t in TASKS}
    acc = {t: (sum(v) / len(v) if v else None) for t, v in per.items()}
    done = [a for a in acc.values() if a is not None]
    return {"per_task": acc, "n_per_task": {t: len(v) for t, v in per.items()},
            "composite": sum(done) / len(TASKS) if len(done) == len(TASKS) else None}


def _composite(by_task, picks):
    return sum(statistics.fmean(by_task[t][i] for i in picks[t]) for t in TASKS) / len(TASKS)


def paired_bootstrap(a, b, n=BOOTSTRAP, seed=SEED):
    """a, b: {item_id: score} on the same items with their tasks: a = {"task": {...}}. Resamples items within each task
    (the same items for both models) and returns the composite difference a - b with a 95% interval."""
    rng = random.Random(seed)
    ids = {t: sorted(set(a[t]) & set(b[t])) for t in TASKS}
    sa = {t: [a[t][i] for i in ids[t]] for t in TASKS}
    sb = {t: [b[t][i] for i in ids[t]] for t in TASKS}
    full = {t: list(range(len(ids[t]))) for t in TASKS}
    diffs = []
    for _ in range(n):
        picks = {t: [rng.randrange(len(ids[t])) for _ in ids[t]] for t in TASKS}
        diffs.append(_composite(sa, picks) - _composite(sb, picks))
    diffs.sort()
    return {"difference": _composite(sa, full) - _composite(sb, full), "low": diffs[int(0.025 * n)],
            "high": diffs[int(0.975 * n) - 1], "resamples": n, "seed": seed}


def by_task(results):
    out = {t: {} for t in TASKS}
    for r in results:
        out[r["task"]][r["item_id"]] = r["score"]
    return out


def select(candidates):
    """candidates: [{"name", "results", "median_latency_s", "peak_memory_mb"}] (eligible models only).
    Returns the winner and why: STATISTICALLY_SUPERIOR when the top model's 95% interval against every other model is
    above 0, else TIE_BROKEN_BY_EFFICIENCY among the models the top one does not beat: lower median latency, then lower
    peak memory, then name."""
    if not candidates:
        return {"winner": None, "rule": "NO_ELIGIBLE_MODEL", "comparisons": []}
    scored = sorted(candidates, key=lambda c: (-summary(c["results"])["composite"], c["name"]))
    if len(scored) == 1:
        return {"winner": scored[0]["name"], "rule": "ONLY_ELIGIBLE_MODEL", "comparisons": []}
    top = scored[0]
    comps = [dict(paired_bootstrap(by_task(top["results"]), by_task(c["results"])), against=c["name"], top=top["name"])
             for c in scored[1:]]
    tied = [top] + [c for c, cmp in zip(scored[1:], comps) if cmp["low"] <= 0]
    if len(tied) == 1:
        return {"winner": top["name"], "rule": "STATISTICALLY_SUPERIOR", "comparisons": comps}
    best = min(tied, key=lambda c: (c["median_latency_s"], c["peak_memory_mb"], c["name"]))
    return {"winner": best["name"], "rule": "TIE_BROKEN_BY_EFFICIENCY", "tied": [c["name"] for c in tied],
            "comparisons": comps}
