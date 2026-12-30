#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export MODE="${1:-drive}"
case "$MODE" in
  demo) requirements=requirements-demo.txt ;;
  samples|drive) requirements=requirements.txt ;;
  *) echo 'Usage: bash run.sh [drive|samples|demo]' >&2; exit 2 ;;
esac
if [ ! -x .venv/bin/python ]; then
  if command -v python3.11 >/dev/null; then python3.11 -m venv .venv
  else python3 -m venv .venv
  fi
fi
py=.venv/bin/python
"$py" -m pip install --disable-pip-version-check --quiet -r "$requirements"
if [ "$MODE" != demo ]; then
  "$py" - <<'PY'
from app.config import Settings,AppError
from app.connectors.drive import authorize
from app.embedding.models import Ollama
import faiss
cfg=Settings.env()
if cfg.mode=="drive":
    try:
        authorize(cfg,interactive=True).close()
    except AppError as e:
        raise SystemExit(f"{e} See README.md for Drive setup.")
health=Ollama(cfg).health()
if not health["reachable"]:
    raise SystemExit("Start 'ollama serve' in another terminal and try again.")
if health["missing"]:
    raise SystemExit("Install the missing models first.\n"+"\n".join("ollama pull "+m for m in health["missing"]))
PY
fi
port="${PORT:-8000}"
echo "DriveMind ($MODE) → http://127.0.0.1:$port"
exec "$py" -m uvicorn app.main:app --host 127.0.0.1 --port "$port" --workers 1
