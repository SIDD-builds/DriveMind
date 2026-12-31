import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]


class AppError(Exception):
    """Only sanitized, user-facing messages go into this exception."""

    def __init__(self, message, status=503):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Settings:
    mode: str = "drive"
    folder: str = ""
    key: str = ""
    ollama: str = "http://127.0.0.1:11434"
    embed: str = "nomic-embed-text"
    chat: str = "llama3.2:3b"
    threshold: float = 0.60
    data: Path = ROOT / "data"
    samples: Path = ROOT / "sample_docs"

    def __post_init__(self):
        if self.mode not in ("drive", "samples", "demo"):
            raise ValueError("MODE must be drive, samples or demo")
        if self.folder and not re.fullmatch(r"[a-zA-Z0-9_-]+", self.folder):
            raise ValueError("DRIVE_FOLDER_ID should be the ID only, without the URL")
        if not 0 <= self.threshold <= 1:
            raise ValueError("MIN_SIMILARITY must be between 0 and 1")

    @classmethod
    def env(cls):
        load_dotenv(ROOT / ".env")
        get = os.getenv
        return cls(
            mode=get("MODE", "drive"),
            folder=get("DRIVE_FOLDER_ID", "").strip(),
            key=get("GOOGLE_APPLICATION_CREDENTIALS", ""),
            ollama=get("OLLAMA_URL", cls.ollama).rstrip("/"),
            embed=get("EMBED_MODEL", cls.embed),
            chat=get("CHAT_MODEL", cls.chat),
            threshold=float(get("MIN_SIMILARITY", str(cls.threshold))),
            data=Path(get("DATA_DIR", str(cls.data))).expanduser(),
        )
