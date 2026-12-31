import hashlib
import threading
from collections import OrderedDict
from time import monotonic
from uuid import uuid4

from app.config import AppError
from app.connectors.drive import Drive, Samples
from app.embedding.models import UNKNOWN, Offline, Ollama
from app.processing.text import chunks, extract
from app.search.index import normalize
from app.search.relevance import rerank
from app.storage import Store


class Knowledge:
    def __init__(self, cfg, source=None, models=None):
        self.cfg = cfg
        self.offline = cfg.mode == "demo"
        self.source = source or (Drive(cfg) if cfg.mode == "drive" else Samples(cfg.samples))
        self.models = models or (Offline() if self.offline else Ollama(cfg))
        # Scope storage to the folder, processing version, embedding model and credentials path.
        scope = (cfg.mode, cfg.folder, cfg.key, cfg.embed, "chunks-v2")
        tag = hashlib.sha256(repr(scope).encode()).hexdigest()[:20]
        self.store = Store(cfg.data / f"{cfg.mode}-{tag}.sqlite3", self.offline)
        self.index = self.store.load()
        self.lock = threading.RLock()
        self.cache = OrderedDict()
        self.job = {"status": "idle"}

    def documents(self):
        with self.lock:
            snapshot = self.index
        docs = {}
        for row in snapshot.rows:
            item = docs.setdefault(
                row["doc_id"],
                {k: row[k] for k in ("doc_id", "source", "file_name")} | {"chunks": 0},
            )
            item["chunks"] += 1
        return list(docs.values())

    def reserve(self):
        with self.lock:
            if self.job["status"] == "running":
                raise AppError("A sync is already running.", 409)
            self.job = {"job_id": uuid4().hex, "status": "running", "processed": 0, "total": 0}
            return self.job.copy()

    def status(self):
        with self.lock:
            return self.job.copy()

    def run(self, force=False, background=False):
        start = monotonic()
        try:
            result = self._sync(force)
        except Exception as exc:
            error = (
                exc
                if isinstance(exc, AppError)
                else AppError("Sync failed. Check source files, permissions and storage.", 500)
            )
            with self.lock:
                self.job.update(status="failed", error=str(error))
            if not background:
                if error is exc:
                    raise
                raise error from exc
            return
        with self.lock:
            self.job.update(result, elapsed_seconds=round(monotonic() - start, 3))
            return self.job.copy()

    def _sync(self, force):
        files = self.source.list()
        with self.lock:
            self.job.update(total=len(files))
        old = self.store.versions()
        removed = old.keys() - {f.id for f in files}
        updates = []
        failed = []
        rejected = set()
        skipped = added = updated = 0
        for n, file in enumerate(files, 1):
            if not force and old.get(file.id) == (file.version, file.name):
                skipped += 1
            else:
                try:
                    pages = extract(file, self.source.read(file))
                    parts = list(chunks(pages))
                except AppError as exc:
                    # Never continue serving stale text from a failed replacement.
                    failed.append({"file_name": file.name, "reason": str(exc)})
                    if file.id in old:
                        rejected.add(file.id)
                else:
                    vectors = normalize(
                        self.models.embed([f"{file.name}\n{text}" for _, text in parts])
                    )
                    if len(vectors) != len(parts):
                        raise AppError("Embedding count mismatch.")
                    updates.append((file, pages, parts, vectors))
                    if file.id in old:
                        updated += 1
                    else:
                        added += 1
            with self.lock:
                self.job.update(processed=n)
        if removed or updates or rejected:
            with self.lock:
                self.index = self.store.publish(removed | rejected, updates)
                self.cache.clear()
        return dict(
            status="partial" if failed else "completed",
            added=added,
            updated=updated,
            skipped=skipped,
            removed=len(removed),
            quarantined=len(rejected),
            failed=failed,
            chunks=len(self.index.rows),
        )

    def ask(self, question, k, doc_id=None, file_name=None):
        key = (question, k, doc_id, file_name)
        with self.lock:
            index = self.index
            if not index.rows:
                raise AppError("Index is empty. Run POST /sync-drive first.", 409)
            if key in self.cache:
                self.cache.move_to_end(key)
                return self.cache[key] | {"cached": True}
        vector = self.models.embed([question], query=True)[0]
        hits = index.search(
            vector,
            k if self.offline else max(20, k),
            0.12 if self.offline else max(0, self.cfg.threshold - 0.09),
            doc_id,
            file_name,
        )
        if not self.offline:
            hits = rerank(question, hits, k, self.cfg.threshold)
        answer, evidence = self.models.answer(question, hits) if hits else (UNKNOWN, [])
        result = {
            "answer": answer,
            "sources": list(dict.fromkeys(x["file_name"] for x in evidence)),
            "citations": evidence,
            "cached": False,
            "mode": self.cfg.mode,
        }
        with self.lock:
            if index is not self.index:
                raise AppError("The index changed during this answer. Retry the question.", 409)
            self.cache[key] = result
            if len(self.cache) > 128:
                self.cache.popitem(last=False)
        return result
