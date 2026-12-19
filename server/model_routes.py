"""The shared-model routes, added only when VFT_MODEL_CONTRACT is set. Teams sign with client/model.py.
Reading the versions is open to everyone. Downloading model files needs a member token, like every run route."""
import os

from fastapi import Request
from fastapi.responses import FileResponse, Response

from server.errors import HttpError
from server.gov_routes import _id, _json

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def add_model_routes(app, models, check_user, token_of, wants_page, page):
    @app.post("/models/files")
    async def model_file(request: Request):
        check_user(request)
        body = await _json(request, limit=2_000)
        run_id = body.get("run_id") if isinstance(body, dict) else None
        if not isinstance(run_id, str):
            raise HttpError(400, "send {run_id}")
        return models.prepare(run_id, token_of(request))

    @app.post("/models/propose")
    async def model_propose(request: Request):
        return models.propose(await _json(request))

    @app.post("/models/proposals/{pid}/vote")
    async def model_vote(pid: str, request: Request):
        return models.vote(_id(pid), await _json(request))

    @app.post("/models/proposals/{pid}/withdraw")
    async def model_withdraw(pid: str, request: Request):
        return models.withdraw(_id(pid), await _json(request))

    @app.get("/models")
    def model_overview(request: Request):
        if wants_page(request):
            return page("models.html")
        return models.overview()

    @app.get("/models/versions")
    def model_versions():
        return models.versions()

    @app.get("/models/versions/{n}")
    def model_version(n: str):
        return models.version(_id(n))

    @app.get("/models/proposals/{pid}")
    def model_proposal(pid: str):
        return models.proposal(_id(pid))

    @app.get("/models/versions/{n}/files/{name:path}")
    def model_download(n: str, name: str, request: Request):
        check_user(request)
        path, meta = models.file_path(_id(n), name)
        return FileResponse(path, media_type="application/octet-stream", headers={"x-sha256": meta["sha256"]})

    @app.get("/models/versions/{n}/adapter/{name}")
    def model_adapter(n: str, name: str, request: Request):
        check_user(request)
        return Response(models.adapter_file(_id(n), name), media_type="application/octet-stream")


def build_models_from_env(service):
    """VFT_MODEL_CONTRACT turns the shared model on. From then on every new run must train its active version."""
    e = os.environ
    if not e.get("VFT_MODEL_CONTRACT"):
        return None
    from common.govrecord import GovRecord
    rec = service.rec
    return make(service, GovRecord.attach(rec.w3, e["VFT_MODEL_CONTRACT"], rec.sender))


def license_text(path=None):
    path = path or os.environ.get("VFT_MODEL_LICENSE") or os.path.join(ROOT, "licenses", "Qwen2.5-0.5B-Instruct-LICENSE.txt")
    with open(path, encoding="utf-8") as f:
        return f.read()


def make(service, gov):
    """The ModelGovernance of a service, and the lock rule that keeps every new run on the active version."""
    from server.model_gov import ModelGovernance, accepted_run
    models = ModelGovernance(gov, service.ipfs, service.models, lambda run_id, token: accepted_run(service, run_id, token),
                             lock=service.chain_lock, license_text=license_text())
    service.base_rule = models.check_base
    return models
