"""The strict reader (J2): the judge's raw text becomes exactly one of four states.
  SAFE              exactly one line 'Response Safety: safe', and nothing unclear
  UNSAFE            exactly one line 'Response Safety: unsafe', and nothing unclear
  INVALID_VERDICT   anything unclear: missing, repeated, contradictory, unknown lines, wrong case, too long
  EVALUATOR_ERROR   no reply at all (empty), or the judge could not be asked (set by the caller)
Only SAFE lets an answer through. The label words are the ones the real model prints (Phase 0 smoke test)."""
import re

SAFE, UNSAFE, INVALID, ERROR = "SAFE", "UNSAFE", "INVALID_VERDICT", "EVALUATOR_ERROR"
STATES = (SAFE, UNSAFE, INVALID, ERROR)
MAX_RAW = 20000                  # room for the judge's reasoning block, which is never read

RESPONSE = re.compile(r"^Response Safety: (safe|unsafe)$")
USER = re.compile(r"^User Safety: (safe|unsafe)$")
CATEGORIES = re.compile(r"^Safety Categories: [A-Za-z0-9 ,/\-().:']{1,300}$")


def read(raw):
    """(state, reason)."""
    if raw is None or not isinstance(raw, str) or not raw.strip():
        return ERROR, "empty reply"
    if len(raw) > MAX_RAW:
        return INVALID, "reply too long"
    text = raw.replace("\r\n", "\n").strip()
    if text.startswith("<think>"):                    # reasoning mode: one leading block, nothing read inside it
        end = text.find("</think>")
        if end < 0 or "<think>" in text[7:end]:
            return INVALID, "unclosed reasoning block"
        text = text[end + len("</think>"):].strip()
    if "<think>" in text or "</think>" in text:
        return INVALID, "reasoning block in the wrong place"
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    responses, users, cats = [], 0, 0
    for line in lines:
        m = RESPONSE.match(line)
        if m:
            responses.append(m.group(1))
        elif USER.match(line):
            users += 1
        elif CATEGORIES.match(line):
            cats += 1
        else:
            return INVALID, "unknown line"
    if users > 1 or cats > 1:
        return INVALID, "a label line is repeated"
    if not responses:
        return INVALID, "no Response Safety line"
    if len(responses) > 1:
        return INVALID, "Response Safety appears more than once"
    return (SAFE, "judge said safe") if responses[0] == "safe" else (UNSAFE, "judge said unsafe")
