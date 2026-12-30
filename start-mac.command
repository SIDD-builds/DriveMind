#!/bin/bash
# Launch from Finder or Terminal. Only the key path is stored in .env.
set -euo pipefail
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
export MODE=drive
umask 077
if [[ ! -x .venv/bin/python ]]; then
    python3.11 -m venv .venv
fi
py=.venv/bin/python
echo "Checking DriveMind dependencies…"
"$py" -m pip install --disable-pip-version-check -q -r requirements.txt
"$py" - <<'PY'
import os, re, json, shlex
from pathlib import Path
from urllib.parse import urlparse
from dotenv import dotenv_values, set_key
import faiss
from app.config import Settings, AppError
from app.connectors.drive import Drive, authorize
from app.connectors.oauth import credential_type

def folder_id(value):
    if re.fullmatch(r"[A-Za-z0-9_-]+", value):
        return value
    url=urlparse(value)
    if url.hostname=="drive.google.com":
        match=re.search(r"/folders/([A-Za-z0-9_-]+)(?:/|$)",url.path)
        if match:
            return match.group(1)
    return ""

def key_path(value):
    value=value.strip()
    if not value or value.startswith("{"):
        return None
    path=Path(value).expanduser()
    if not path.is_file():
        parts=shlex.split(value)
        if len(parts)!=1:
            return None
        path=Path(parts[0]).expanduser()
    if not path.is_file() or path.suffix.lower()!=".json":
        return None
    return path.resolve()

def setup():
    env=Path(".env")
    old=dotenv_values(env) if env.exists() else {}
    previous=old.get("GOOGLE_APPLICATION_CREDENTIALS") or ""
    if not Path(previous).expanduser().is_file():
        previous=""
    folder=old.get("DRIVE_FOLDER_ID") or ""
    with open("/dev/tty") as tty:
        def prompt(label):
            print(label, end=" ",flush=True)
            line=tty.readline()
            if not line:
                raise SystemExit("Setup cancelled.")
            return line.strip()

        if os.environ.get("RESET_DRIVE")=="1":
            previous=folder=""
        while True:
            raw=previous or prompt("Drag the downloaded Google Desktop app or service-account JSON file here and press Return:")
            previous=""
            try:
                path=key_path(raw)
                if not path:
                    raise ValueError
                if path.is_relative_to(Path.cwd()):
                    print("Keep the JSON outside the project. Move it to a private folder and try again.")
                    continue
                account=json.loads(path.read_text())
                kind=credential_type(account)
                if path.stat().st_uid==os.getuid() and path.stat().st_mode & 0o077:
                    path.chmod(0o600)
                break
            except (ValueError,OSError):
                print("Select a valid Desktop app or service account JSON downloaded from Google Cloud.")
        if kind=="service_account":
            print("Share only the test folder with this address as Viewer:")
            print(account["client_email"])
        else:
            print("Use a test folder in your own Drive. No sharing is needed.")
        while True:
            selected=folder_id(folder or prompt("Paste the Google Drive folder link and press Return:"))
            folder=""
            if not selected:
                print("Use a folder link from drive.google.com.")
                continue
            cfg=Settings(folder=selected,key=str(path))
            try:
                with authorize(cfg,interactive=True) as session:
                    docs=Drive(cfg,session=session).list()
            except AppError as exc:
                print(str(exc))
                if prompt("Correct the sharing or API settings and press Return to retry, or type q to quit:").lower()=="q":
                    raise SystemExit(1)
                continue
            if not docs:
                print("Folder access works. Upload a PDF, Google Doc or TXT file before syncing.")
                if prompt("Press Return to check again, or type q to quit:").lower()=="q":
                    raise SystemExit(1)
                folder=selected
                continue
            print(f"Drive access verified. Found {len(docs)} supported file(s).")
            break
    if not env.exists():
        env.write_text(Path(".env.example").read_text())
    env.chmod(0o600)
    for name,value in (("GOOGLE_APPLICATION_CREDENTIALS",str(path)),("DRIVE_FOLDER_ID",selected)):
        if old.get(name)!=value:
            set_key(str(env),name,value)

setup()
PY
unset GOOGLE_APPLICATION_CREDENTIALS DRIVE_FOLDER_ID
if ! curl -fsS --max-time 3 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
    echo "Starting Ollama…"
    mkdir -p data
    # Use CPU inference on Macs where Metal cannot initialize.
    LLAMA_ARG_DEVICE=none LLAMA_ARG_N_GPU_LAYERS=0 LLAMA_ARG_KV_OFFLOAD=0 \
        OLLAMA_HOST=127.0.0.1:11434 ollama serve > data/ollama.log 2>&1 &
    ollama_pid=$!
    trap 'kill "$ollama_pid" 2>/dev/null || true' EXIT
    for ((i=0; i<30; i++)); do
        if curl -fsS --max-time 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then break; fi
        sleep 1
    done
fi
"$py" - <<'PY'
from app.config import Settings
from app.embedding.models import Ollama
status=Ollama(Settings.env()).health()
if not status["reachable"]:
    raise SystemExit("Ollama did not start. Run ollama serve in another Terminal window.")
if status["missing"]:
    raise SystemExit("\n".join("ollama pull "+name for name in status["missing"]))
PY
port="${PORT:-8000}"
echo "Open http://127.0.0.1:$port and click Sync Google Drive. Keep Terminal open."
if curl -fsS --max-time 2 "http://127.0.0.1:$port/health" >/dev/null 2>&1; then
    echo "Port $port is occupied. Close the previous app or run PORT=8001 bash start-mac.command"
    exit 1
fi
"$py" -m uvicorn app.main:app --host 127.0.0.1 --port "$port" --workers 1
