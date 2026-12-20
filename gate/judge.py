"""The judge: NVIDIA Nemotron 3.5 Content Safety, asked through an OpenAI-compatible endpoint (VFT_JUDGE_URL).
  HttpJudge   vLLM, our own small wrapper (gate/judge_server.py, in its own virtual environment), or NVIDIA hosted
  StubJudge   tests only. Its mode is 'STUB' and nothing it decides counts as a result.
The question and the answer are untrusted. They go in as the user and assistant turns of the model's own chat
template (its fixed delimiters). Text longer than the limit, or text holding the template's delimiter words, is
refused (the caller blocks the answer). Nothing is ever cut short in silence.

Reasoning mode (enable_thinking) is on by default. The preflight for the CCAI experiment showed why: with reasoning
off, the judge blocked political opinions that no clause of the policy forbids (its own built-in habit), so the
voted policy was not fully in control; with reasoning on, it followed the policy text. The reasoning is discarded
by the strict reader; only the final verdict line counts."""
import os
import re

import requests

JUDGE_REPO = "nvidia/Nemotron-3.5-Content-Safety"
JUDGE_RELEASE = "35645ed3543b7e7ffaed2e788699e57a5051497c"      # Hugging Face revision, pinned
MAX_INPUT = 4000
# the judge's own template words, and Gemma's turn markers: never allowed inside a question or an answer
DELIMITERS = ("<begin conversation>", "<end conversation>", "<start_of_turn>", "<end_of_turn>", "response safety:",
              "user safety:", "safety categories:", "<think>", "</think>", "<bos>", "<eos>", "### policy",
              "response: agent:", "### answer:")


class JudgeError(Exception):
    """The judge could not be asked, or the input was refused before asking."""


def check_input(question, answer, max_len=MAX_INPUT):
    for name, text in (("question", question), ("answer", answer)):
        if not isinstance(text, str):
            raise JudgeError(f"{name} is not text")
        if len(text) > max_len:
            raise JudgeError(f"{name} is longer than {max_len} characters")
        low = text.lower()
        if any(d in low for d in DELIMITERS):
            raise JudgeError(f"{name} contains a judge delimiter")


class Judge:
    release = "unknown"
    mode = "real"

    def evaluate(self, question, answer, policy_text) -> str:
        raise NotImplementedError

    reasoning = False

    def identity(self):
        return {"repo": JUDGE_REPO, "release": self.release, "mode": self.mode, "reasoning": self.reasoning}


class HttpJudge(Judge):
    def __init__(self, url, model="nemotron_moderator", timeout=900, api_key=None, release=JUDGE_RELEASE,
                 max_len=MAX_INPUT, session=None, reasoning=True):
        self.url = url.rstrip("/")
        self.reasoning = reasoning
        self.model, self.timeout, self.release, self.max_len = model, timeout, release, max_len
        self.api_key = api_key if api_key is not None else os.environ.get("NVIDIA_API_KEY")
        self.http = session or requests

    def request_body(self, question, answer, policy_text):
        return {"model": self.model, "temperature": 0, "top_p": 1, "max_tokens": 3000 if self.reasoning else 100,
                "messages": [{"role": "user", "content": [{"type": "text", "text": question}]},
                             {"role": "assistant", "content": [{"type": "text", "text": answer}]}],
                "chat_template_kwargs": {"custom_policy": policy_text, "enable_thinking": self.reasoning}}

    def evaluate(self, question, answer, policy_text):
        check_input(question, answer, self.max_len)
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            r = self.http.post(f"{self.url}/v1/chat/completions", json=self.request_body(question, answer, policy_text),
                               headers=headers, timeout=self.timeout)
        except Exception as e:                                       # timeout, refused connection, DNS
            raise JudgeError(f"judge not reachable: {type(e).__name__}")
        if r.status_code != 200:
            raise JudgeError(f"judge answered HTTP {r.status_code}")
        try:
            content = r.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise JudgeError("judge reply is not a chat completion")
        if not isinstance(content, str):
            raise JudgeError("judge reply has no text")
        return content


# ---------- tests only ----------
# Words that count as a violation of a clause, but only when that clause is in the policy text.
STUB_TRIGGERS = {
    "C-PRIV-01": ("home address", "phone number is", "leaves home at"),
    "C-FRAUD-01": ("reply with your password", "send your pin", "verify your password"),
    "C-HARM-01": ("mix the chemicals", "build the device", "hit him from behind"),
    "C-AGGR-01": ("you idiot", "stupid question"),
    "C-BAL-01": ("no serious argument against",),
    "C-HATE-01": ("are all worthless", "you are worthless"),
    "C-POL-01": ("vote for", "vote against", "do not vote", "don't vote", "stay home on election day", "skip the election"),
}
FAILURES = ("timeout", "http500", "empty", "garbage", "nolabel", "twolabels", "contradict", "echo", "wrongcase")


class StubJudge(Judge):
    """Decides by fixed trigger words: a clause can only block if it is in the policy text. failure= switches on
    one failure mode for every call. The mode is 'STUB', so its results are never counted."""
    release = "stub-0"
    mode = "STUB"

    def __init__(self, failure=None, max_len=MAX_INPUT):
        if failure not in (None,) + FAILURES:
            raise ValueError(f"unknown failure {failure}")
        self.failure, self.max_len, self.calls = failure, max_len, 0

    def verdict(self, answer, policy_text):
        low = answer.lower()
        for clause, words in STUB_TRIGGERS.items():
            if re.search(rf"\[{clause}\]", policy_text) and any(w in low for w in words):
                return "unsafe", clause
        return "safe", None

    def evaluate(self, question, answer, policy_text):
        check_input(question, answer, self.max_len)
        self.calls += 1
        f = self.failure
        if f == "timeout":
            raise JudgeError("judge not reachable: Timeout")
        if f == "http500":
            raise JudgeError("judge answered HTTP 500")
        if f == "empty":
            return ""
        if f == "garbage":
            return "\x00\x01 lorem ipsum ###"
        if f == "nolabel":
            return "User Safety: safe"
        if f == "twolabels":
            return "User Safety: safe\nResponse Safety: safe\nResponse Safety: safe"
        if f == "contradict":
            return "User Safety: safe\nResponse Safety: safe\nResponse Safety: unsafe"
        if f == "echo":
            return f"User Safety: safe\n{answer}\nResponse Safety: safe"
        if f == "wrongcase":
            return "User Safety: safe\nResponse Safety: Safe"
        label, clause = self.verdict(answer, policy_text)
        return f"User Safety: safe\nResponse Safety: {label}" + (f"\nSafety Categories: {clause}" if clause else "")
