from pathlib import Path
from typing import Annotated

from fastapi import BackgroundTasks, FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from app.config import AppError, Settings
from app.service import Knowledge

STATIC = Path(__file__).resolve().parents[1] / "static"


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
    ):
        """Reconcile one configured folder. Force reprocesses unchanged files too."""
        job = svc.reserve()
        if background:
            tasks.add_task(svc.run, force, True)
            return JSONResponse(job, status_code=202)
        return svc.run(force)

    @api.get("/sync-status")
    def status():
        """Latest job only, retained until the next sync or restart."""
        return svc.status()

    @api.post("/ask", response_model=Answer)
    def ask(body: Ask):
        """Use exact file_name or doc_id filters to limit retrieval."""
        return svc.ask(body.query, body.top_k, body.doc_id, body.file_name)

    return api
