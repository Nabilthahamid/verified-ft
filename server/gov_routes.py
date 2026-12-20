"""The governance routes and the gated answer route, added to the app only when governance is turned on
(VFT_GOV_CONTRACT). The website page is read-only: it has no forms. Teams sign with client/gov.py."""
import json
import os
import re

from fastapi import Request

from server.errors import HttpError

MAX_BODY = 70_000


async def _json(request: Request, limit=MAX_BODY):
    data = await request.body()
    if len(data) > limit:
        raise HttpError(413, "the body is too large")
    try:
        return json.loads(data or b"{}")
    except ValueError:
        raise HttpError(400, "body is not JSON")


def _id(value):
    if not re.fullmatch(r"\d{1,9}", value or ""):
        raise HttpError(404, "no such item")
    return int(value)


def add_governance_routes(app, gov, wants_page, page):
    @app.post("/governance/files")
    async def gov_file(request: Request):
        data = await request.body()
        if len(data) > MAX_BODY:
            raise HttpError(413, "the file is too large")
        return gov.add_file(data)

    @app.post("/governance/propose")
    async def gov_propose(request: Request):
        return gov.propose(await _json(request))

    @app.post("/governance/proposals/{pid}/vote")
    async def gov_vote(pid: str, request: Request):
        return gov.vote(_id(pid), await _json(request))

    @app.post("/governance/proposals/{pid}/withdraw")
    async def gov_withdraw(pid: str, request: Request):
        return gov.withdraw(_id(pid), await _json(request))

    @app.get("/governance")
    def gov_overview(request: Request):
        if wants_page(request):
            return page("governance.html")
        return gov.overview()

    @app.get("/governance/versions")
    def gov_versions():
        return gov.versions()

    @app.get("/governance/versions/{n}")
    def gov_version(n: str):
        return gov.version(_id(n))

    @app.get("/governance/proposals/{pid}")
    def gov_proposal(pid: str):
        return gov.proposal(_id(pid))


def add_gate_route(app, gate, check_user):
    @app.post("/v1/ask")
    async def ask(request: Request):
        check_user(request)                                   # the same token check as every other route
        body = await _json(request, limit=20_000)
        question = body.get("question") if isinstance(body, dict) else None
        if not isinstance(question, str) or not question.strip():
            raise HttpError(400, "send {question: text}")
        d = gate.ask(question)
        return {"request_id": d.request_id, "decision": d.decision, "answer": d.text,
                "constitution_version": d.version}

    @app.get("/v1/gate")
    def gate_status():
        return gate.status()


def add_check_route(app, checker, check_user):
    @app.get("/runs/{run_id}/constitution-check")
    def constitution_check(run_id: str, request: Request):
        check_user(request)                                   # any signed-in member: the questions are public rules
        if not re.fullmatch(r"[0-9a-f]{32}", run_id):
            raise HttpError(404, "no such run")
        return checker.status(run_id)


def build_governance_from_env(service):
    """VFT_GOV_CONTRACT turns governance on. VFT_JUDGE_URL (and optional VFT_JUDGE_MODEL, NVIDIA_API_KEY) and
    VFT_GATE_RUN (an accepted run to serve) turn the gate and the constitution check on. VFT_SUITES_DIR holds the
    test suites (ccog_suite_v<N>.json); a suite is used only if its hash was anchored on the rules contract.
    Returns (governance, gate, checker), each None when it is off."""
    e = os.environ
    if not e.get("VFT_GOV_CONTRACT"):
        return None, None, None
    from common.govrecord import GovRecord
    from server.governance import Governance
    rec = service.rec
    gov = GovRecord.attach(rec.w3, e["VFT_GOV_CONTRACT"], rec.sender)
    governance = Governance(gov, service.ipfs, lock=service.chain_lock)
    if not (e.get("VFT_JUDGE_URL") and e.get("VFT_GATE_RUN")):
        return governance, None, None
    from gate.audit import AuditLog, audit_secret
    from gate.judge import HttpJudge
    from gate.loader import PolicyLoader
    from gate.model_check import ModelCheck
    from gate.pipeline import Gate, runner_for_run
    judge = HttpJudge(e["VFT_JUDGE_URL"], model=e.get("VFT_JUDGE_MODEL", "nemotron_moderator"))
    loader = PolicyLoader(gov, service.ipfs, judge, lock=service.chain_lock,
                          max_stale=int(e.get("VFT_GATE_MAX_STALE_SECONDS", "300")))
    audit = AuditLog(os.path.join(e.get("VFT_WORKDIR", "work"), "gate"), audit_secret(service.master), gov=gov,
                     ipfs=service.ipfs, lock=service.chain_lock)
    gate = Gate(loader, judge, audit, runner=runner_for_run(service, e["VFT_GATE_RUN"]))
    from common.suite import committed
    checker = ModelCheck(gate, lambda run_id: runner_for_run(service, run_id), service.accepted_runs,
                         os.path.join(e.get("VFT_WORKDIR", "work"), "checks"),
                         committed(gov, e.get("VFT_SUITES_DIR", os.path.join(e.get("VFT_WORKDIR", "work"), "suites"))),
                         gov=gov, ipfs=service.ipfs, lock=service.chain_lock)
    return governance, gate, checker
