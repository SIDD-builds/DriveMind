"""SQLite is the durable source of truth for both vectors and metadata."""

import json
import sqlite3
from contextlib import closing, contextmanager

from app.search.index import Index


class Store:
    def __init__(self, path, offline):
        self.path = path
        self.offline = offline
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS documents(
                    doc_id TEXT PRIMARY KEY, file_name TEXT NOT NULL, mime TEXT NOT NULL,
                    version TEXT NOT NULL, source TEXT NOT NULL, pages TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chunks(
                    chunk_id INTEGER PRIMARY KEY, doc_id TEXT REFERENCES documents(doc_id) ON DELETE CASCADE,
                    position INTEGER, page INTEGER, text TEXT NOT NULL, vector BLOB NOT NULL,
                    UNIQUE(doc_id,position)
                );
            """)

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=30)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db

    def snapshot(self, db):
        rows = [
            dict(r)
            for r in db.execute("""SELECT chunk_id,doc_id,file_name,source,position,page,text,vector
                     FROM chunks JOIN documents USING(doc_id) ORDER BY chunk_id""")
        ]
        return Index(rows, self.offline)

    def load(self):
        with self.transaction() as db:
            return self.snapshot(db)

    def versions(self):
        with self.transaction() as db:
            return {
                r["doc_id"]: (r["version"], r["file_name"])
                for r in db.execute("SELECT doc_id,version,file_name FROM documents")
            }

    def publish(self, removed, updates):
        with self.transaction() as db:
            db.executemany("DELETE FROM documents WHERE doc_id=?", [(i,) for i in removed])
            for file, pages, parts, vectors in updates:
                db.execute("DELETE FROM documents WHERE doc_id=?", (file.id,))
                db.execute(
                    "INSERT INTO documents VALUES(?,?,?,?,?,?)",
                    (
                        file.id,
                        file.name,
                        file.mime,
                        file.version,
                        file.source,
                        json.dumps(pages, ensure_ascii=False),
                    ),
                )
                db.executemany(
                    "INSERT INTO chunks(doc_id,position,page,text,vector) VALUES(?,?,?,?,?)",
                    [
                        (file.id, i, page, text, v.astype("<f4").tobytes())
                        for i, ((page, text), v) in enumerate(zip(parts, vectors, strict=True))
                    ],
                )
            # Build before commit. A bad vector or failed index build rolls back the transaction.
            return self.snapshot(db)
