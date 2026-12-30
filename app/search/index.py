import numpy as np

from app.config import AppError


def normalize(vectors):
    try:
        matrix = np.array(vectors, dtype=np.float32, order="C")
        if matrix.ndim != 2 or not matrix.shape[1]:
            raise ValueError
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        if not np.isfinite(norms).all() or (norms <= 0).any():
            raise ValueError
        return matrix / norms
    except (TypeError, ValueError) as exc:
        raise AppError("Invalid embedding shape or values. Check EMBED_MODEL.") from exc


class Index:
    """Immutable generation. Row positions always refer to this generation's metadata."""

    def __init__(self, rows, offline=False):
        self.rows = rows
        self.index = None
        self.vectors = None
        if not rows:
            return
        self.vectors = normalize([np.frombuffer(row["vector"], dtype="<f4") for row in rows])
        if not offline:
            try:
                import faiss
            except ImportError as exc:
                raise AppError("Install requirements.txt to enable FAISS.") from exc
            self.index = faiss.IndexFlatIP(self.vectors.shape[1])
            self.index.add(self.vectors)

    def search(self, vector, k, minimum, doc_id=None, file_name=None):
        if not self.rows:
            return []
        q = normalize([vector])
        if q.shape[1] != self.vectors.shape[1]:
            raise AppError("Embedding dimension changed. Run a forced sync.")
        # Filter before ranking so even a small file gets its own top K.
        if doc_id or file_name or self.index is None:
            ids = np.array(
                [
                    i
                    for i, row in enumerate(self.rows)
                    if (not doc_id or row["doc_id"] == doc_id)
                    and (not file_name or row["file_name"] == file_name)
                ],
                dtype=int,
            )
            scores = self.vectors[ids] @ q[0]
            pairs = [(scores[i], ids[i]) for i in np.argsort(-scores)[:k]]
        else:
            scores, ids = self.index.search(q, min(k, len(self.rows)))
            pairs = zip(scores[0], ids[0], strict=True)
        return [
            {key: value for key, value in self.rows[i].items() if key != "vector"}
            | {"score": round(float(score), 4)}
            for score, i in pairs
            if score >= minimum and i >= 0
        ]
