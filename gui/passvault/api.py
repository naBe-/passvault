"""The /api/v1 JSON API shared by the web frontend, the GNOME app and the importer.

Entry paths are sent as ONE percent-encoded URL segment (slashes as %2F), so
`/api/v1/entries/web%2Fx/otp` is unambiguous: path "web/x", action "otp".
"""

import logging
import time
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from . import entry_format, otp, passgen, security
from .errors import GpgError, InvalidPath, NotFound
from .importer.session import ImportRejected, ImportSession
from .paths import validate_entry_path
from .store import PassStore

API_VERSION = 1
CLIPBOARD_CLEAR_SECONDS = 45
MAX_FILE_BYTES = 10 * 1024 * 1024
ENTRY_PREFIX = b"/api/v1/entries/"

log = logging.getLogger("passvault")


class ContentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str


class StructuredBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["login", "token", "note", "key", "env", "config"]
    secret: str | None = None
    fields: dict[str, str] = {}
    body: str = ""
    otp_uri: str | None = None


class MoveBody(BaseModel):
    to: str


class GenerateBody(BaseModel):
    length: int = 24
    symbols: bool = True


class ScanBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dir: str


class ChromeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    csv: str


class CommitItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    path: str
    type: str
    overwrite: bool = False
    split: bool = False
    account_paths: list[str] = []


class CommitBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session: str
    items: list[CommitItem]


class ShredBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session: str
    ids: list[str]


def _local_path(raw: str) -> Path:
    p = Path(raw.strip()).expanduser()
    return p if p.is_absolute() else Path.home() / p


class _BadRequest(Exception):
    def __init__(self, status: int, code: str):
        self.status, self.code = status, code


def _entry_target(request: Request) -> tuple[str, str | None]:
    """Split the raw URL into (validated entry path, optional action)."""
    raw = request.scope.get("raw_path") or request.url.path.encode()
    rest = raw.split(b"?", 1)[0][len(ENTRY_PREFIX):].decode("latin-1")
    parts = rest.split("/")
    if len(parts) > 2:
        raise InvalidPath(rest)
    try:
        decoded = unquote(parts[0], errors="strict")
    except UnicodeDecodeError:
        raise InvalidPath(rest)
    path = validate_entry_path(decoded)
    return path, (parts[1] if len(parts) == 2 else None)


def create_app(store: PassStore, *, token: str, port: int, static_dir: Path | None = None) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    security.install(app, token=token, port=port)

    # -- errors (never leak tracebacks or stderr beyond its first line) ------
    @app.exception_handler(InvalidPath)
    async def _invalid(_r, _e):
        return JSONResponse({"error": "invalid_path"}, status_code=400)

    @app.exception_handler(NotFound)
    async def _missing(_r, _e):
        return JSONResponse({"error": "not_found"}, status_code=404)

    @app.exception_handler(GpgError)
    async def _gpg(_r, e):
        return JSONResponse({"error": "gpg_failed", "detail": str(e)}, status_code=502)

    @app.exception_handler(_BadRequest)
    async def _bad(_r, e):
        return JSONResponse({"error": e.code}, status_code=e.status)

    @app.exception_handler(Exception)
    async def _internal(_r, e):
        log.error("internal error: %s", type(e).__name__)
        return JSONResponse({"error": "internal"}, status_code=500)

    # -- routes --------------------------------------------------------------
    @app.get("/api/v1/health")
    def health():
        return {"api": API_VERSION, "store": str(store.store_dir),
                "clipboard_clear_seconds": CLIPBOARD_CLEAR_SECONDS}

    @app.get("/api/v1/items")
    def items():
        return {"items": [{"path": i.path, "kind": i.kind} for i in store.list()]}

    @app.get("/api/v1/entries/{_rest:path}")
    def get_entry(request: Request, _rest: str):
        path, action = _entry_target(request)
        content = store.read(path)
        e = entry_format.parse(content)
        # pass-otp `append` puts the otpauth line at the end, after notes:
        # show a code for it too (it stays in the body when editing).
        otp_any = e.otp_uri or next((l.strip() for l in content.splitlines()
                                     if l.strip().startswith("otpauth://")), None)
        if action is None:
            return {"path": path, "type": e.type, "secret": e.secret, "fields": e.fields,
                    "body": e.body, "otp": otp_any is not None, "otp_uri": e.otp_uri,
                    "content": content}
        if action == "otp":
            if not otp_any:
                raise NotFound(path)
            try:
                code, remaining = otp.totp(otp_any, time.time())
            except ValueError:
                raise _BadRequest(422, "invalid_otp")
            return {"code": code, "remaining": remaining}
        raise NotFound(action)

    @app.put("/api/v1/entries/{_rest:path}")
    def put_entry(request: Request, _rest: str, body: ContentBody | StructuredBody):
        path, action = _entry_target(request)
        if action is not None:
            raise NotFound(action)
        if isinstance(body, ContentBody):
            content = body.content
        elif body.type in entry_format.VERBATIM_TYPES and (body.secret or body.fields or body.otp_uri):
            # Verbatim types store only `body`; refuse rather than drop data.
            raise _BadRequest(422, "verbatim_type_takes_body_only")
        else:
            content = entry_format.serialize(entry_format.Entry(
                body.type, body.secret, dict(body.fields), body.body, body.otp_uri))
        store.write(path, content)
        return {"path": path}

    @app.post("/api/v1/entries/{_rest:path}")
    def post_entry(request: Request, _rest: str, body: MoveBody):
        path, action = _entry_target(request)
        if action != "move":
            raise NotFound(action or path)
        dst = validate_entry_path(body.to)
        store.move(path, dst)
        return {"path": dst}

    @app.delete("/api/v1/entries/{_rest:path}", status_code=204)
    def delete_entry(request: Request, _rest: str):
        path, action = _entry_target(request)
        if action is not None:
            raise NotFound(action)
        store.delete(path)
        return Response(status_code=204)

    @app.get("/api/v1/files/{path:path}")
    def get_file(path: str):
        p = validate_entry_path(path)
        data = store.read_file(p)
        name = Path(p).name
        ascii_name = name.encode("ascii", "replace").decode().replace("?", "_").replace('"', "_")
        disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"
        return Response(data, media_type="application/octet-stream",
                        headers={"Content-Disposition": disposition})

    @app.put("/api/v1/files/{path:path}")
    async def put_file(request: Request, path: str):
        p = validate_entry_path(path)
        try:
            declared = int(request.headers.get("content-length") or 0)
        except ValueError:
            raise _BadRequest(400, "bad_content_length")
        if declared > MAX_FILE_BYTES:
            raise _BadRequest(413, "too_large")
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_FILE_BYTES:
                raise _BadRequest(413, "too_large")
            chunks.append(chunk)
        await run_in_threadpool(store.write_file, p, b"".join(chunks))
        return {"path": p}

    @app.post("/api/v1/generate")
    def generate(body: GenerateBody):
        try:
            return {"password": passgen.generate(body.length, body.symbols)}
        except ValueError:
            raise _BadRequest(422, "invalid_length")

    # -- import (one session at a time: a new scan drops the previous plaintext) --
    app.state.import_session = None

    def _session(sid: str) -> ImportSession:
        sess = app.state.import_session
        if sess is None or sess.id != sid:
            raise _BadRequest(409, "stale_session")
        return sess

    @app.post("/api/v1/import/scan")
    def import_scan(body: ScanBody):
        root = _local_path(body.dir)
        if not root.is_dir():
            raise _BadRequest(400, "not_a_directory")
        app.state.import_session = None
        app.state.import_session = ImportSession.from_folder(store, root)
        return {**app.state.import_session.public(), "root": str(root)}

    @app.post("/api/v1/import/chrome")
    def import_chrome(body: ChromeBody):
        f = _local_path(body.csv)
        if not f.is_file():
            raise _BadRequest(400, "not_a_file")
        if f.stat().st_size > MAX_FILE_BYTES:
            raise _BadRequest(413, "too_large")
        app.state.import_session = None
        try:
            app.state.import_session = ImportSession.from_chrome(store, f)
        except (ValueError, UnicodeDecodeError):
            raise _BadRequest(400, "invalid_csv")
        return {**app.state.import_session.public(), "csv": str(f)}

    @app.post("/api/v1/import/commit")
    def import_commit(body: CommitBody):
        sess = _session(body.session)
        try:
            results = sess.commit([i.model_dump() for i in body.items])
        except ImportRejected as e:
            return JSONResponse({"error": "invalid_items", "problems": e.problems}, status_code=400)
        return {"results": results}

    @app.post("/api/v1/import/shred")
    def import_shred(body: ShredBody):
        return _session(body.session).shred(body.ids)

    @app.post("/api/v1/sync")
    def sync():
        r = store.sync()
        return {"ok": r.ok, "detail": r.detail}

    @app.get("/api/v1/log")
    def git_log(limit: int = Query(20, ge=1, le=500)):
        return {"commits": [{"hash": c.hash, "date": c.date, "message": c.message}
                            for c in store.log(limit)]}

    if static_dir is not None:
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")

    return app
