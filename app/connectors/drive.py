"""Read one folder tree. Build a complete inventory before reconciling deletions."""

import json
from collections import deque
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from app.config import AppError
from app.connectors.oauth import SCOPE, credential_type, desktop_credentials

PDF = "application/pdf"
DOC = "application/vnd.google-apps.document"
TXT = "text/plain"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
EXCLUDED_FOLDERS = {"archive", "restricted"}
FOLDER = "application/vnd.google-apps.folder"
SUPPORTED = {PDF, DOC, TXT}
BASE = "https://www.googleapis.com/drive/v3/files"
LIMIT = 20 * 1024 * 1024


@dataclass(frozen=True)
class File:
    id: str
    name: str
    mime: str
    version: str
    source: str = "gdrive"


def authorize(settings, *, interactive=False):
    if not settings.key or not settings.folder:
        raise AppError("Set DRIVE_FOLDER_ID and GOOGLE_APPLICATION_CREDENTIALS in .env.")
    try:
        from google.auth.transport.requests import AuthorizedSession
        from google.oauth2.service_account import Credentials

        info = json.loads(Path(settings.key).expanduser().read_text())
        if credential_type(info) == "desktop":
            creds = desktop_credentials(info, interactive=interactive)
        else:
            creds = Credentials.from_service_account_info(info, scopes=[SCOPE])
        session = AuthorizedSession(creds)
        retry = Retry(
            total=3,
            backoff_factor=0.5,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods={"GET"},
        )
        session.mount("https://", HTTPAdapter(max_retries=retry))
        return session
    except ImportError as exc:
        raise AppError("Install requirements.txt for Google Drive support.") from exc
    except AppError:
        raise
    except (ValueError, OSError, KeyError) as exc:
        raise AppError(
            "Check the Google Desktop app or service-account JSON and its local file path."
        ) from exc

    except Exception as exc:
        raise AppError(
            "Google sign-in failed. Check OAuth access and retry from Terminal."
        ) from exc


class Drive:
    def __init__(self, settings, session=None):
        self.settings = settings
        self.session = session

    def _get(self, path, params, *, binary=False):
        if self.session is None:
            self.session = authorize(self.settings)
        try:
            with self.session.get(BASE + path, params=params, timeout=(10, 60), stream=binary) as r:
                if r.status_code in (401, 403, 404):
                    raise AppError(
                        f"Drive HTTP {r.status_code}. Check API access, folder ID and Viewer permission.",
                        502,
                    )
                r.raise_for_status()
                if not binary:
                    return r.json()
                data = bytearray()
                for block in r.iter_content(65536):
                    if len(data) + len(block) > LIMIT:
                        raise AppError("File exceeds the 20 MiB limit.", 422)
                    data.extend(block)
                return bytes(data)
        except AppError:
            raise
        except (requests.RequestException, ValueError) as exc:
            raise AppError(
                "Drive request failed. Check connection, export size and API quota.", 502
            ) from exc
        except Exception as exc:
            # Google authentication errors may include a token or service account email.
            raise AppError(
                "Google authorization failed. Check Google access and the system clock.", 502
            ) from exc

    def list(self):
        root = self.settings.folder
        info = self._get(
            "/" + root, {"fields": "name,mimeType,trashed,driveId", "supportsAllDrives": "true"}
        )
        if info.get("trashed") or info.get("mimeType") != FOLDER:
            raise AppError("Configured Drive item must be an accessible, active folder.", 422)
        if info.get("name", "").strip().casefold() in EXCLUDED_FOLDERS:
            raise AppError("This folder is excluded from indexing.", 403)
        todo = deque([root])
        visited = set()
        files = {}
        while todo:
            folder = todo.popleft()
            if folder in visited:
                continue
            visited.add(folder)
            params = {
                "q": f"'{folder}' in parents and trashed = false",
                "fields": "nextPageToken,incompleteSearch,files(id,name,mimeType,version,modifiedTime)",
                "pageSize": 1000,
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if info.get("driveId"):
                params.update(corpora="drive", driveId=info["driveId"])
            while True:
                result = self._get("", params)
                if result.get("incompleteSearch") or not isinstance(result.get("files"), list):
                    raise AppError(
                        "Incomplete Drive inventory. Sync cancelled to avoid accidental removals.",
                        502,
                    )
                for row in result["files"]:
                    mime = row["mimeType"]
                    if mime == FOLDER:
                        if row["name"].strip().casefold() not in EXCLUDED_FOLDERS:
                            todo.append(row["id"])
                    elif mime in SUPPORTED:
                        version = str(row.get("version") or row.get("modifiedTime") or "")
                        if not version:
                            raise AppError("Drive returned incomplete version metadata.", 502)
                        files[row["id"]] = File(row["id"], row["name"], mime, version)
                if not result.get("nextPageToken"):
                    break
                params["pageToken"] = result["nextPageToken"]
        return list(files.values())

    def read(self, file):
        if file.mime == DOC:
            return self._get(f"/{file.id}/export", {"mimeType": DOCX}, binary=True)
        return self._get(f"/{file.id}", {"alt": "media", "supportsAllDrives": "true"}, binary=True)


class Samples:
    def __init__(self, folder):
        self.folder = folder

    def list(self):
        files = []
        for path in sorted(self.folder.iterdir()):
            mime = {".pdf": PDF, ".txt": TXT}.get(path.suffix.lower())
            if mime and path.is_file() and not path.is_symlink():
                files.append(
                    File(
                        path.name, path.name, mime, sha256(path.read_bytes()).hexdigest(), "sample"
                    )
                )
        return files

    def read(self, file):
        return (self.folder / file.id).read_bytes()
