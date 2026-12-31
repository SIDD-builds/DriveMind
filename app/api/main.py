import re
from dataclasses import replace
from pathlib import Path
from threading import Lock
from typing import Annotated

from fastapi import BackgroundTasks, FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from app.config import AppError, Settings
from app.service import Knowledge

STATIC = Path(__file__).resolve().parents[1] / "static"


class FolderSelection(BaseModel):
    folder_url: str = Field(
        max_length=2048,
        pattern=(
            r"^https://drive\.google\.com/(?:drive/(?:u/[0-9]+/)?)?folders/"
            r"[A-Za-z0-9_-]+/?(?:[?#][^\s]*)?$"
        ),
    )


class Ask(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    query: str = Field(min_length=1, max_length=1500, examples=["What is our refund policy?"])
    top_k: int = Field(default=5, ge=1, le=8)
    doc_id: str | None = Field(default=None, min_length=1, max_length=512)
    file_name: str | None = Field(default=None, min_length=1, max_length=512)


class Citation(BaseModel):
    doc_id: str
    file_name: str
    source: str
    chunk_id: int
    position: int
    page: int | None
    score: float
    text: str


class Answer(BaseModel):
    answer: str
    sources: list[str]
    citations: list[Citation]
    cached: bool
    mode: str


def create_app(service=None):
    svc = service or Knowledge(Settings.env())
    selection_lock = Lock()
    api = FastAPI(
        title="DriveMind",
        version="1.0.0",
        description="Sync a folder and ask questions grounded in its documents.",
    )
    api.mount("/static", StaticFiles(directory=STATIC), name="static")

    @api.exception_handler(AppError)
    async def handle(request: Request, exc: AppError):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status)

    @api.get("/", include_in_schema=False)
    def home():
        return FileResponse(STATIC / "index.html")

    @api.get("/health")
    def health():
        cfg = svc.cfg
        ready = cfg.mode != "drive" or bool(
            cfg.folder and cfg.key and Path(cfg.key).expanduser().is_file()
        )
        models = None if svc.offline else svc.models.health()
        ok = ready and (svc.offline or (models["reachable"] and not models["missing"]))
        return {
            "status": "ok" if ok else "needs_setup",
            "mode": cfg.mode,
            "source_configured": ready,
            "folder_id": cfg.folder if cfg.mode == "drive" else None,
            "ollama": models,
            "search": "lexical demo" if svc.offline else "FAISS",
        }

    @api.get("/documents")
    def documents():
        return svc.documents()

    @api.get("/stats")
    def stats():
        docs = svc.documents()
        return {
            "mode": svc.cfg.mode,
            "documents": len(docs),
            "chunks": sum(d["chunks"] for d in docs),
        }

    @api.post("/sync-drive", responses={202: {"description": "Background sync accepted"}})
    def sync(
        tasks: BackgroundTasks,
        background: Annotated[bool, Query(description="Poll /sync-status for progress")] = False,
        force: bool = False,
        selection: FolderSelection | None = None,
    ):
        """Reconcile one configured folder. Force reprocesses unchanged files too."""
        nonlocal svc
        if not selection_lock.acquire(blocking=False):
            raise AppError("A sync is already running.", 409)
        try:
            target = svc
            if selection:
                if svc.cfg.mode != "drive":
                    raise AppError("Folder selection requires Drive mode.", 422)
                folder = re.split(r"[?#]", selection.folder_url)[0].rstrip("/").split("/")[-1]
                if folder != svc.cfg.folder:
                    if svc.status().get("status") == "running":
                        raise AppError("A sync is already running.", 409)
                    target = Knowledge(replace(svc.cfg, folder=folder))
            job = target.reserve()
            if background and target is svc:
                tasks.add_task(target.run, force, True)
                return JSONResponse(job, status_code=202)
            # Publish a new folder only after its complete inventory is reconciled.
            result = target.run(force)
            svc = target
            return result
        finally:
            selection_lock.release()

    @api.get("/sync-status")
    def status():
        """Latest job only, retained until the next sync or restart."""
        return svc.status()

    @api.post("/ask", response_model=Answer)
    def ask(body: Ask):
        """Use exact file_name or doc_id filters to limit retrieval."""
        return svc.ask(body.query, body.top_k, body.doc_id, body.file_name)

    return api
