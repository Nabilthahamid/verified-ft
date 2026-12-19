"""The web server (FastAPI). Only these routes exist. There is no PUT, PATCH or edit route, so "cannot edit" is true by
construction. Run:  python -m server.app   (settings come from environment variables, see build_service_from_env)."""
import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from contextlib import asynccontextmanager
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from common.connection import is_local
from server.service import HttpError, Service

WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
SITE = {"/": "index.html", "/how": "how.html", "/start": "start.html", "/rules": "rules.html", "/register": "register.html",
        "/account": "account.html"}


def page(name):
    with open(os.path.join(WEB, name), encoding="utf-8") as f:
        return HTMLResponse(f.read())


def token_of(request: Request):
    h = request.headers.get("authorization", "")
    if not h.lower().startswith("bearer ") or len(h) < 10:
        raise HttpError(401, "send your token as 'Authorization: Bearer <token>'")
    return h[7:].strip()


def wants_page(request: Request):
    return "text/html" in request.headers.get("accept", "") and "authorization" not in request.headers


async def read_limited(f: UploadFile, limit: int):
    data = await f.read(limit + 1)
    if len(data) > limit:
        raise HttpError(413, f"{f.filename or 'a file'} is too large")
    return data


def create_app(service: Service, background=True, signup=None, governance=None, gate=None, models=None):
    @asynccontextmanager
    async def lifespan(app):
        if background:
            service.recover()                     # close every run that was open when the server last stopped
            service.start_background()
            if governance:
                governance.start_loop()           # finish and activate proposals when due (anyone may)
            if gate:
                gate.start_background()           # reload the policy when a new version is active
            if models:
                models.start_loop()               # the same for shared-model versions
        yield
        service.stop()
        for part in (governance, gate, models):
            if part:
                part.stop()

    app = FastAPI(lifespan=lifespan)
    app.state.service = service
    app.mount("/static", StaticFiles(directory=os.path.join(WEB, "static")), name="static")
    for url, name in SITE.items():                         # the public pages: landing, how it works, get started, rules
        app.add_api_route(url, (lambda n: (lambda: page(n)))(name), methods=["GET"], include_in_schema=False)

    @app.exception_handler(HttpError)
    async def http_error(_request, e: HttpError):
        return JSONResponse({"detail": e.message}, status_code=e.status, media_type="application/json")

    # ---------- a member's own place in the invite tree ----------
    def member(request: Request):
        owner = service._user(token_of(request))                  # also refuses a blocked account
        if not service.book:
            raise HttpError(404, "this server keeps no invite list")
        return service.book.enroll(owner.hex())

    @app.get("/account/info")
    def account_info(request: Request):
        ident = member(request)
        return {**service.book.about(ident), "invites_on": bool(signup and signup.mode == "invite")}

    @app.post("/account/invite")
    async def invite(request: Request):
        ident = member(request)
        if not signup or signup.mode != "invite":
            raise HttpError(403, "this server does not use invite codes")
        try:
            body = json.loads((await request.body())[:2000] or b"{}")
        except ValueError:
            raise HttpError(400, "body is not JSON")
        return {"code": service.book.make_code(body.get("for") if isinstance(body, dict) else None, by=ident)}

    # ---------- public sign-up (off unless the operator turns it on) ----------
    @app.get("/signup-info")
    def signup_info():
        return {"mode": signup.mode if signup else "off", "gpu": service.replay_env.get("gpu")}

    @app.post("/register")
    async def register(request: Request):
        if not signup:
            raise HttpError(403, "sign-up is closed on this server")
        try:
            body = json.loads((await request.body())[:2000] or b"{}")
        except ValueError:
            raise HttpError(400, "body is not JSON")
        who = request.client.host if request.client else "?"
        if who in ("127.0.0.1", "::1"):                     # behind a tunnel or proxy on this PC: it names the real caller
            who = request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for", who).split(",")[-1].strip()
        return {"token": signup.register(body.get("code") if isinstance(body, dict) else None, who)}

    @app.get("/download/verified-ft-client.zip")
    def download():
        if not signup:
            raise HttpError(404, "download is not turned on")
        return Response(signup.client_zip(), media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="verified-ft-client.zip"'})

    @app.post("/structure-check")
    async def structure_check(request: Request):
        token = token_of(request)
        try:
            body = await request.json()
        except ValueError:
            raise HttpError(400, "body is not JSON")
        body = body if isinstance(body, dict) else {}
        return service.check_structure(token, body.get("files"), body.get("vft"))

    @app.post("/runs")
    def start(request: Request):
        return {"run_id": service.start_run(token_of(request))}

    @app.post("/runs/{run_id}/inputs")
    async def inputs(run_id: str, request: Request, dataset: UploadFile = File(...), codebase: UploadFile = File(...),
                     filter: UploadFile = File(...), settings: str = Form("{}"), filter_kind: str = Form("code"),
                     env: str = Form("")):
        token, lim = token_of(request), service.limits
        try:
            parsed = json.loads(settings)
        except ValueError:
            raise HttpError(400, "settings is not valid JSON")
        d, c, f = (await read_limited(dataset, lim["dataset"]), await read_limited(codebase, lim["codebase"]),
                   await read_limited(filter, lim["filter"]))
        try:
            env_obj = json.loads(env) if env else None
        except ValueError:
            raise HttpError(400, "env is not valid JSON")
        return service.store_inputs(run_id, token, d, c, f, parsed, filter_kind, env_obj)

    @app.post("/runs/{run_id}/project")
    async def project(run_id: str, request: Request, codebase: UploadFile = File(...), env: str = Form("")):
        token = token_of(request)
        blob = await read_limited(codebase, service.limits["codebase"] + service.limits["dataset"])
        try:
            env_obj = json.loads(env) if env else None
        except ValueError:
            raise HttpError(400, "env is not valid JSON")
        return service.store_project(run_id, token, blob, env_obj)

    @app.get("/runs/{run_id}/plan")
    def plan(run_id: str, request: Request):
        p = service.plan(run_id, token_of(request))
        return JSONResponse({"detail": "wait"}, status_code=202) if p is None else p

    @app.post("/runs/{run_id}/log")
    async def log(run_id: str, request: Request):
        token = token_of(request)
        try:
            body = await request.json()
        except ValueError:
            raise HttpError(400, "body is not JSON")
        service.log(run_id, token, body.get("files", {}) if isinstance(body, dict) else None)
        return {}

    @app.post("/runs/{run_id}/finish")
    async def finish(run_id: str, request: Request):
        token = token_of(request)
        form = await request.form()
        files = []
        for item in form.getlist("files"):
            if not hasattr(item, "read"):
                raise HttpError(400, "send the files as multipart parts named 'files'")
            files.append((item.filename or "", await read_limited(item, service.limits["file"])))
        service.finish(run_id, token, files)
        return {}

    @app.post("/runs/{run_id}/cancel")
    async def cancel(run_id: str, request: Request):
        token = token_of(request)
        try:
            reason = (await request.json()).get("reason", "cancelled by the user")
        except Exception:
            reason = "cancelled by the user"
        service.cancel(run_id, token, reason)
        return {}

    @app.get("/runs")
    def list_runs(request: Request):
        if wants_page(request):
            return page("dashboard.html")
        return service.list_runs(token_of(request))

    @app.get("/runs/{run_id}")
    def show(run_id: str, request: Request):
        if wants_page(request):
            return page("run.html")
        return service.describe(run_id, token_of(request))

    @app.get("/runs/{run_id}/trace")
    def trace(run_id: str, request: Request):
        return service.trace(run_id, token_of(request))

    # ---------- the viewer: read only ----------
    @app.get("/runs/{run_id}/contents")
    def contents(run_id: str, request: Request):
        return service.contents(run_id, token_of(request))

    @app.get("/runs/{run_id}/file")
    def file(run_id: str, path: str, request: Request):
        return service.file(run_id, token_of(request), path)

    @app.get("/runs/{run_id}/rows")
    def rows(run_id: str, path: str, request: Request, offset: int = 0, limit: int = 50):
        return service.rows(run_id, token_of(request), path, offset, limit)

    @app.get("/runs/{run_id}/logs")
    def logs(run_id: str, request: Request):
        return service.logs(run_id, token_of(request))

    @app.get("/runs/{run_id}/stored")
    def stored(run_id: str, request: Request):
        return service.stored(run_id, token_of(request))

    @app.get("/runs/{run_id}/block/{root}")
    def block(run_id: str, root: str, request: Request, cid: str = ""):
        return Response(service.block(run_id, token_of(request), root, cid or root), media_type="application/octet-stream")

    @app.post("/runs/{run_id}/submit")
    def submit(run_id: str, request: Request):
        service.submit(run_id, token_of(request))
        return {}

    @app.post("/runs/{run_id}/delete")
    def delete(run_id: str, request: Request):
        service.delete(run_id, token_of(request))
        return {}

    if governance:
        from server.gov_routes import add_governance_routes
        add_governance_routes(app, governance, wants_page, page)
    if gate:
        from server.gov_routes import add_gate_route
        add_gate_route(app, gate, lambda request: service._user(token_of(request)))
    if models:
        from server.model_routes import add_model_routes
        add_model_routes(app, models, lambda request: service._user(token_of(request)), token_of)
    return app


def build_service_from_env():
    """VFT_RPC (default http://127.0.0.1:8545), VFT_CONTRACT (address from server.admin deploy), VFT_MASTER_KEY (64 hex),
    VFT_IPFS (default http://127.0.0.1:5001/api/v0), VFT_MODEL_DIR, VFT_WORKDIR (default work), VFT_DEVICE (default cuda),
    VFT_MODEL_STORE (base models for user projects, default ~/.vft/models), VFT_MIN_KEEP (default 0.7), VFT_IDLE_SECONDS (default 120), VFT_SENDER (default: the node's first account)."""
    from web3 import Web3
    from common.chainrecord import ChainRecord
    from common.crypt import master_key_from_env
    from server.invites import InviteBook
    from server.ipfs import Ipfs
    e = os.environ
    w3 = Web3(Web3.HTTPProvider(e.get("VFT_RPC", "http://127.0.0.1:8545")))
    rec = ChainRecord.attach(w3, e["VFT_CONTRACT"], e.get("VFT_SENDER") or w3.eth.accounts[0])
    service = Service(rec, Ipfs(e.get("VFT_IPFS", "http://127.0.0.1:5001/api/v0")), master_key_from_env(),
                   e["VFT_MODEL_DIR"], e.get("VFT_WORKDIR", "work"), device=e.get("VFT_DEVICE", "cuda"),
                   min_keep=float(e.get("VFT_MIN_KEEP", "0.7")), idle_seconds=int(e.get("VFT_IDLE_SECONDS", "120")),
                   models=e.get("VFT_MODEL_STORE"))
    service.book = InviteBook(e.get("VFT_WORKDIR", "work"))
    return service


def main():
    import uvicorn
    host, port = os.environ.get("VFT_HOST", "127.0.0.1"), int(os.environ.get("VFT_PORT", "8000"))
    cert, key = os.environ.get("VFT_TLS_CERT"), os.environ.get("VFT_TLS_KEY")
    if not is_local(host) and not (cert and key):
        sys.exit("Other PCs may only connect by HTTPS: set VFT_TLS_CERT and VFT_TLS_KEY, or use scripts/run_server.py --share")
    service = build_service_from_env()
    from server.gov_routes import build_governance_from_env
    governance, gate = build_governance_from_env(service)
    from server.model_routes import build_models_from_env
    models = build_models_from_env(service)
    uvicorn.run(create_app(service, governance=governance, gate=gate, models=models), host=host, port=port,
                ssl_certfile=cert, ssl_keyfile=key)


if __name__ == "__main__":
    main()
