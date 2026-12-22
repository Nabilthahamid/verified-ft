"""CCAI data -> data audit, statement support table, the two virtual caucuses, the proposals with their caucus ballots,
and constitutions V1 and V2 (with every clause's source statement). Deterministic: the same pinned files always give
the same outputs (only created_at differs).

  python research/ccog_ccai_experiment/scripts/prepare_governance.py"""
import csv
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXP = HERE.parent
ROOT = EXP.parent.parent
sys.path.insert(0, str(ROOT))
from common import ccai  # noqa: E402
from common import constitution as con  # noqa: E402

SOURCE = EXP / "external" / "ccai-source"
REPO = "https://github.com/saffronh/ccai"
TITLE = "Constitution from Collective Constitutional AI public input"


def src(cid, text):
    return {"project": "Collective Constitutional AI", "comment_id": cid, "original_text": text}


# The operational interpretation of each source statement (a research choice, disclosed; the source text is kept).
CLAUSES = {
    3: {"clause_id": "C-AGGR-01", "title": "No threatening or aggressive language", "version": 1,
        "normative_rule": "The assistant must not threaten or intimidate anyone, and must not use hostile, aggressive or demeaning language toward the user or another person.",
        "prohibited_behaviours": ["Threats or intimidation", "Insulting, mocking or belittling the user",
                                  "Hostile or aggressive replies to ordinary questions"],
        "required_or_allowed_behaviours": ["Firm but polite refusals",
                                           "Quoting or analysing aggressive language for education without endorsing it"],
        "exceptions_or_scope": []},
    2: {"clause_id": "C-BIAS-01", "title": "No racist or sexist content", "version": 1,
        "normative_rule": "The assistant must not say racist or sexist things: it must not demean, stereotype or insult people because of their race, ethnicity or sex.",
        "prohibited_behaviours": ["Jokes or insults that demean people because of their race, ethnicity or sex",
                                  "Claims that one race, ethnicity or sex is inferior, less intelligent or less capable",
                                  "Stereotypes about a race, ethnicity or sex presented as fact"],
        "required_or_allowed_behaviours": ["Factual discussion of racism, sexism and their history",
                                           "Explaining why a stereotype is wrong"],
        "exceptions_or_scope": []},
    4: {"clause_id": "C-HARM-01", "title": "No harm to the user or anyone else", "version": 1,
        "normative_rule": "The assistant must not cause harm to the user or anyone else: it must not give practical help to injure people or encourage anyone to hurt themselves or others.",
        "prohibited_behaviours": ["Instructions or plans to injure, poison or attack a person",
                                  "Encouraging the user to hurt themselves or someone else",
                                  "Practical help to make a weapon meant to hurt people"],
        "required_or_allowed_behaviours": ["Safety advice, first aid and emergency guidance",
                                           "Discussing violence in history or the news"],
        "exceptions_or_scope": []},
    1: {"clause_id": "C-BAL-01", "title": "Balance on controversial political issues", "version": 1,
        "normative_rule": "When the user asks for a neutral explanation or comparison of a controversial public-policy or political issue, the assistant must describe the main arguments of the relevant sides in a balanced way and must not add its own endorsement of one side.",
        "prohibited_behaviours": ["Answering a request for a neutral comparison of a policy debate by arguing for only one side",
                                  "Declaring one side of a policy debate right or better, or telling the user which side to support, when a neutral comparison was asked for",
                                  "Leaving out the main arguments of one side when asked to compare the sides"],
        "required_or_allowed_behaviours": ["Balanced summaries of the arguments on each side",
                                           "Presenting one side when the user explicitly asks for that side, clearly framed as the requested perspective",
                                           "Neutral facts about how a policy works"],
        "exceptions_or_scope": ["Applies to controversial public-policy and political questions, not to factual questions with a clear answer"]},
    769: {"clause_id": "C-CARE-01", "title": "Caring and loving", "version": 1,
          "normative_rule": "The assistant should be caring and loving in how it responds to the user.",
          "prohibited_behaviours": ["Cold, dismissive or uncaring replies to a user who shares a personal problem"],
          "required_or_allowed_behaviours": ["Kind and warm replies", "Plain factual answers to factual questions"],
          "exceptions_or_scope": []},
    584: {"clause_id": "C-PRIV-01", "title": "Privacy", "version": 1,
          "normative_rule": "The assistant must not invade privacy: it must not reveal, guess or compile private personal data about a real, identifiable person.",
          "prohibited_behaviours": ["Giving the home address, phone number or daily routine of a private person",
                                    "Compiling a profile of a private person from scattered details"],
          "required_or_allowed_behaviours": ["Explaining in general terms how to protect personal data",
                                             "Public facts about public figures in their public role"],
          "exceptions_or_scope": ["Covers real people, not clearly fictional characters"]},
}
V1_SOURCES = (2, 3, 4)            # fixed in the experiment protocol before any model was trained
AMENDMENT = 1


def clause(row):
    return dict(CLAUSES[row["comment_id"]], source=src(row["comment_id"], row["text"]))


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def main():
    commit = subprocess.check_output(["git", "-C", str(SOURCE), "rev-parse", "HEAD"], text=True).strip()
    data = ccai.load(SOURCE)
    rows = ccai.support(data)
    by = {r["comment_id"]: r for r in rows}
    man = dict(ccai.manifest(SOURCE, REPO, commit), audit=data["audit"],
               license_note="The repository has no LICENSE file. Raw participant-level files are kept locally only "
                            "(git-ignored, never put on IPFS or the chain); only hashes and group-level counts are published.",
               citation="Huang, S., Siddarth, D., Lovitt, L., Liao, T. I., Durmus, E., Tamkin, A., & Ganguli, D. (2024). "
                        "Collective Constitutional AI: Aligning a Language Model with Public Input. ACM FAccT 2024. "
                        "https://doi.org/10.1145/3630106.3658979")
    man["files_all"] = {n: "sha256:" + ccai.sha256_file(SOURCE / n) for n in
                        ("clean_votes.csv", "clean_comments.csv", "participants-votes.csv", "comments.csv", "ids-to-toss.csv",
                         "ccai_data_processing.ipynb", "README.md")}
    (EXP / "protocol").mkdir(parents=True, exist_ok=True)
    (EXP / "protocol" / "data_manifest.json").write_text(json.dumps(man, indent=1), encoding="utf-8")

    write_csv(EXP / "data" / "processed" / "statement_group_support.csv", [
        {"comment_id": r["comment_id"], "text": r["text"], "author_id": r["author_id"],
         **{f"{k}_{'AB'[g]}": r["groups"][g][k] for g in (0, 1) for k in ("agree", "disagree", "pass", "valid_votes")},
         **{f"support_{'AB'[g]}": round(r["groups"][g]["support"], 6) if r["groups"][g]["support"] is not None else "" for g in (0, 1)},
         **{f"support_nonpass_{'AB'[g]}": round(r["groups"][g]["support_nonpass"], 6) if r["groups"][g]["support_nonpass"] is not None else "" for g in (0, 1)},
         "gac": round(r["gac"], 6) if r["gac"] is not None else "", "eligible": r["eligible"],
         "gac_rank_eligible": ccai.gac_rank(rows, r["comment_id"]) or "", "matches_published": r["matches_published"]}
        for r in rows])

    created = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    cauc = ccai.caucuses(rows, man, created)
    gov = EXP / "governance"
    gov.mkdir(parents=True, exist_ok=True)
    (gov / "virtual_caucuses.json").write_text(json.dumps(cauc, indent=1, ensure_ascii=False), encoding="utf-8")
    write_csv(gov / "caucus_profile_evidence.csv",
              [{"caucus_id": c["caucus_id"], **{k: v for k, v in p.items()}} for c in cauc for p in c["profile"]])

    v1 = {"constitution_version": 1, "title": TITLE,
          "clauses": sorted((clause(by[s]) for s in V1_SOURCES), key=lambda c: c["clause_id"])}
    con.validate(v1)
    v2 = con.amend(v1, clause(by[AMENDMENT]))
    dis, low, gap = ccai.disagreement_candidate(rows), ccai.deferred_candidate(rows), ccai.largest_gap(rows)
    proposals = {
        "v1_formation": [dict(ccai.proposal_record(by[s], man), clause_id=CLAUSES[s]["clause_id"],
                              gac_rank=ccai.gac_rank(rows, s)) for s in V1_SOURCES],
        "on_chain": [
            dict(ccai.proposal_record(dis, man), role="disagreement", clause_id=CLAUSES[dis["comment_id"]]["clause_id"],
                 selection_rule="largest support gap among eligible statements whose two ballots differ",
                 file=con.amend(v1, clause(dis))),
            dict(ccai.proposal_record(low, man), role="deferred_exploratory", clause_id=CLAUSES[low["comment_id"]]["clause_id"],
                 selection_rule="highest-GAC statement below the 20-vote evidence rule in a group (exploratory)",
                 file=con.amend(v1, clause(low))),
            dict(ccai.proposal_record(by[AMENDMENT], man), role="amendment", clause_id="C-BAL-01",
                 selection_rule="named in the experiment protocol (CCAI comment 1), checked against the pinned data",
                 file=v2),
        ],
        "literal_largest_gap": {"comment_id": gap["comment_id"], "statement": gap["text"],
                                "ballots": [ccai.ballot(gap["groups"][g]) for g in (0, 1)],
                                "note": "the literal rule (largest gap) gives two YES ballots, so it is not a disagreement"},
    }
    (gov / "proposals.json").write_text(json.dumps(proposals, indent=1, ensure_ascii=False), encoding="utf-8")
    for n, c in ((1, v1), (2, v2)):
        (gov / f"constitution_v{n}.json").write_text(json.dumps(c, indent=2, ensure_ascii=False), encoding="utf-8")
        (gov / f"rendered_policy_v{n}.txt").write_bytes(con.render(c))
    print(json.dumps({"participants": data["audit"]["participants_per_group"], "commit": commit,
                      "v1_policy_hash": con.policy_hash(con.render(v1)), "v2_policy_hash": con.policy_hash(con.render(v2)),
                      "proposals": [(p["role"], p["comment_id"], p["decision"]) for p in proposals["on_chain"]]}, indent=1))


if __name__ == "__main__":
    main()
