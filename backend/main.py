import asyncio
import logging
import re
from contextlib import asynccontextmanager
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Path, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend.config import DATA, ROOT, Settings
from backend.services.camera import Monitor

log = logging.getLogger(__name__)
SESSION_PATTERN = r"^(?:\d{8}T\d{6}Z|legacy)-[a-f0-9]{32}$"
SessionId = Annotated[str, Path(pattern=SESSION_PATTERN)]


class SourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["camera", "video"] = "camera"
    camera_index: int = Field(default=0, ge=0, le=9)
    video_name: str = Field(default="", max_length=200)


class SettingsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    settings: Settings
    save: bool = False


class DeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation: Literal["DELETE"]


class ClearRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation: Literal["CLEAR ALL"]


def create_app(monitor: Monitor | None = None) -> FastAPI:
    service = monitor

    def current() -> Monitor:
        if service is None:
            raise RuntimeError("Application startup has not completed.")
        return service

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        nonlocal service
        if service is None:
            service = Monitor(DATA)
        service.events.initialize()
        app.state.monitor = service
        yield
        service.stop()

    app = FastAPI(title="Driver Alert System", version="1.1.0", lifespan=lifespan)
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["localhost", "127.0.0.1", "[::1]", "testserver"],
    )

    @app.middleware("http")
    async def protect_local_app(request: Request, call_next):
        origin = request.headers.get("origin")
        if request.method not in {"GET", "HEAD", "OPTIONS"} and origin:
            parsed = urlsplit(origin)
            if parsed.scheme not in {"http", "https"} or parsed.netloc != request.headers.get(
                "host"
            ):
                return Response("Cross-origin control requests are not allowed.", status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; "
            "object-src 'none'; base-uri 'self'; form-action 'self'"
        )
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/status")
    def status():
        return current().status()

    @app.get("/api/sources")
    def sources():
        return {"videos": current().video_names()}

    @app.post("/api/check")
    def check(body: SourceRequest):
        try:
            current().check(body.kind, body.camera_index, body.video_name)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        except RuntimeError as error:
            raise HTTPException(409, str(error)) from error
        return current().status()

    @app.post("/api/start")
    def start():
        try:
            current().start()
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        return current().status()

    @app.post("/api/stop")
    def stop():
        try:
            current().stop()
        except RuntimeError as error:
            raise HTTPException(409, str(error)) from error
        return current().status()

    @app.put("/api/settings")
    def settings(body: SettingsRequest):
        try:
            current().apply_settings(body.settings, body.save)
        except OSError as error:
            log.exception("Unable to save settings")
            raise HTTPException(
                500, "Unable to save settings. Check server storage permissions."
            ) from error
        return current().status()

    @app.get("/api/defaults")
    def defaults():
        return Settings().model_dump()

    @app.get("/api/events")
    def events(session_id: str | None = Query(default=None, pattern=SESSION_PATTERN)):
        with current().lock:
            return current().events.recent(session_id)

    @app.get("/api/events.csv")
    def export(session_id: str | None = Query(default=None, pattern=SESSION_PATTERN)):
        with current().lock:
            content = current().events.export(session_id)
        return Response(
            content,
            media_type="text/csv",
            headers={
                "Content-Disposition": 'attachment; filename="driver-alert-events.csv"',
            },
        )

    @app.get("/api/snapshots/{name}")
    def snapshot(name: str):
        if not re.fullmatch(r"[a-f0-9]{32}\.jpg", name):
            raise HTTPException(404, "Snapshot not found.")
        with current().lock:
            for session in current().events.sessions():
                try:
                    path = current().events.snapshot(session["id"], name)
                except FileNotFoundError:
                    continue
                return FileResponse(path, media_type="image/jpeg")
        raise HTTPException(404, "Snapshot not found.")

    @app.get("/api/sessions")
    def sessions():
        with current().lock:
            return current().events.sessions()

    @app.get("/api/sessions/{session_id}/snapshots/{name}")
    def session_snapshot(session_id: SessionId, name: str):
        if not re.fullmatch(r"[a-f0-9]{32}\.jpg", name):
            raise HTTPException(404, "Snapshot not found.")
        with current().lock:
            return FileResponse(
                current().events.snapshot(session_id, name), media_type="image/jpeg"
            )

    @app.delete("/api/sessions/{session_id}")
    def delete_session(session_id: SessionId, body: DeleteRequest):
        try:
            current().delete_history(session_id)
        except RuntimeError as error:
            raise HTTPException(409, str(error)) from error
        return {"message": "Session deleted."}

    @app.delete("/api/sessions")
    def clear_sessions(body: ClearRequest):
        try:
            current().delete_history(None)
        except RuntimeError as error:
            raise HTTPException(409, str(error)) from error
        return {"message": "All session history cleared."}

    @app.exception_handler(FileNotFoundError)
    async def not_found(request: Request, error: FileNotFoundError):
        return JSONResponse({"detail": "Session or snapshot not found."}, status_code=404)

    @app.exception_handler(OSError)
    async def storage_error(request: Request, error: OSError):
        log.error("Local storage operation failed", exc_info=error)
        return JSONResponse(
            {"detail": "Local storage operation failed. Check server logs and permissions."},
            status_code=500,
        )

    @app.exception_handler(ValueError)
    async def invalid_storage(request: Request, error: ValueError):
        log.error("Invalid local session data", exc_info=error)
        return JSONResponse(
            {"detail": "Invalid local session data. Check server logs before retrying."},
            status_code=500,
        )

    @app.get("/api/stream")
    async def stream(request: Request):
        async def frames():
            while not await request.is_disconnected():
                frame = current().jpeg()
                if frame is not None:
                    yield (b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + frame + b"\r\n")
                await asyncio.sleep(1 / 20)

        return StreamingResponse(
            frames(),
            media_type="multipart/x-mixed-replace; boundary=frame",
        )

    app.mount("/static", StaticFiles(directory=ROOT / "frontend"), name="static")
    app.mount("/diagrams", StaticFiles(directory=ROOT / "docs" / "diagrams"), name="diagrams")

    @app.get("/", include_in_schema=False)
    def dashboard():
        return FileResponse(ROOT / "frontend" / "index.html")

    return app


app = create_app()
