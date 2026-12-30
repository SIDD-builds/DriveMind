# DriveMind

Ask questions about a Google Drive folder and check the passages behind each answer. A read-only connector indexes PDF files, native Google Docs and UTF-8 text, including nested folders. The FastAPI app includes a small browser UI, interactive API docs, a local vector index and a command-line check.

## Choose a run mode

| Command | Documents | Search and answers |
| --- | --- | --- |
| `bash run.sh drive` | One shared Drive folder | Ollama embeddings, FAISS and local LLM |
| `bash run.sh samples` | Included fictional policies | Same models and search as Drive |
| `bash run.sh demo` | Included fictional policies | Offline keyword vectors and verbatim excerpts, no LLM or Drive access |

Use Python 3.11 on macOS or Linux. Run the commands from the repository root. The launcher creates `.venv` if needed and installs dependencies. A fresh installation requires package access. The launcher defaults to **drive** and overrides MODE in .env. After startup open [DriveMind](http://127.0.0.1:8000) or [Swagger UI](http://127.0.0.1:8000/docs). Use `PORT=8001 bash run.sh demo` if port 8000 is occupied.

**Quick preview** — run `bash run.sh demo`. The UI automatically indexes the samples on the first visit. This checks the interface, extraction, persistence and search without credentials. For the actual assignment use **drive**.

## Run with Google Drive

1. Install [Ollama](https://ollama.com/download). If the local server is stopped, open a separate terminal and run `ollama serve`. Check `ollama list` and pull any missing models.

   ```sh
   ollama pull nomic-embed-text
   ollama pull llama3.2:3b
   ```

2. In a Google Cloud project, enable the [Drive API](https://console.cloud.google.com/apis/library/drive.googleapis.com). Create a [service account](https://console.cloud.google.com/iam-admin/serviceaccounts) without project-level roles. Under **Keys**, create a JSON key if your organization allows it. Save it outside the repository and restrict the file to your user. Never paste the key into a prompt or commit it.
3. Create a dedicated Drive folder. Upload `sample_docs/Refunds.pdf` and `sample_docs/Leave.txt`. Create a **native Google Doc** named **Payments** and paste the contents of `sample_docs/Payments.txt` into it. This exercises all three supported formats.
4. Share that folder with the service account's `client_email` as **Viewer**. Copy the folder ID from the part after `/folders/` in its URL, excluding any query string. [Google's sharing guide](https://developers.google.com/workspace/guides/create-credentials).
5. Run `cp -n .env.example .env`. Edit the following two entries in `.env` using your real values.

   ```dotenv
   DRIVE_FOLDER_ID=your_folder_id
   GOOGLE_APPLICATION_CREDENTIALS=/absolute/path/to/reader.json
   ```

6. Run `bash run.sh drive`. Click **Sync Google Drive** and wait for the counts. Ask **What is our refund policy?** Expand the citation to inspect the passage and open the original document.

If your organization blocks key creation or external sharing, use an authorized test folder and service account. You can test the model pipeline independently with `bash run.sh samples`.

## API

The API defaults to port 8000. The two required calls work without a UI.

```sh
curl -sS -X POST http://127.0.0.1:8000/sync-drive
curl -sS http://127.0.0.1:8000/documents
curl -sS -X POST http://127.0.0.1:8000/ask \
  -H 'Content-Type: application/json' \
  -d '{"query":"What is our refund policy?"}'
```

| Method | Route | Behavior |
| --- | --- | --- |
| POST | `/sync-drive` | Reconcile files and return a summary. Optional `?force=true` reprocesses every file. |
| POST | `/sync-drive?background=true` | Return HTTP 202 with a job ID. A second concurrent sync returns 409. |
| GET | `/sync-status` | Latest job's ID, status, progress and per-file failures. |
| POST | `/ask` | Required `query` (1–1500 characters), optional `top_k` (1–8, default 5), `file_name` and `doc_id`. Both filters are exact and combine with AND. |
| GET | `/documents` | Indexed file names, source, IDs and chunk counts. |
| GET | `/stats` | Mode and total documents and passages. |
| GET | `/health` | Model availability and local configuration. The first sync verifies Drive permissions. |

**Example responses** below show the expected answer and source fields for the fictional Drive corpus. Model wording varies. Responses also include `mode`, `cached` and `citations` with the document ID, source, passage text, similarity score, position, chunk ID and PDF page where available. [Recorded offline API output](examples/offline.json) contains four complete responses from the excerpt-only preview.

| Question | Expected answer | Sources |
| --- | --- | --- |
| How long after delivery can I request a refund? | Within 14 calendar days of delivery, subject to the condition and exclusion rules. | Refunds.pdf |
| When will an approved refund arrive? | Within 5 to 7 business days, to the original payment method. | Payments |
| Can I take 3 days of casual leave during probation? | More than 2 consecutive days requires prior written approval from the reporting manager. | Leave.txt |
| What is the CEO salary? | I couldn't find enough information in the indexed documents to answer that. | None |

Use a document ID to distinguish duplicate file names. A filtered request looks like this.

```json
{"query":"Which items are final sale?","file_name":"Refunds.pdf","top_k":3}
```

A sync with a few unreadable files returns `partial` and a `failed` list. Inspect this field even on HTTP 200. An empty index returns 409 on questions. Malformed inputs return 422. Upstream failures can return 502 or 503.

## Architecture

```mermaid
flowchart TD
  A[POST /sync-drive] --> B[Drive inventory and version diff]
  B --> C[Download PDF or TXT / export Google Doc]
  C --> D[Extract pages and split text]
  D --> E[Batch Ollama embeddings]
  E --> F[(SQLite documents, chunks and vectors)]
  F --> G[In-memory FAISS index]
  H[POST /ask] --> I[Query embedding]
  I --> G
  G --> J[Ranked passages and metadata]
  J --> K[Ollama structured answer]
  K --> L[Validated citation IDs and source files]
```

- **Connector** in `app/connectors/` checks the folder, follows pages and subfolders, downloads binary files and exports Google Docs as plain text. It requests read-only Drive access. Sharing determines which files the account can see.
- **Processing** in `app/processing/` uses pypdf, UTF-8 decoding and Unicode normalization. Each PDF page is split separately for precise page citations. Windows target 1,400 characters with up to 200 characters of overlap, preferring paragraphs, lines, sentences and words. Character limits are approximate token controls.
- **Embedding** in `app/embedding/` sends up to 32 passages per batch per document. The default model uses distinct search document and query prefixes. File names help retrieval. The index uses normalized float32 vectors.
- **Storage and search** in `app/storage.py` and `app/search/` keep extracted pages, text, metadata and vectors together in SQLite. FAISS IndexFlatIP ranks all normalized vectors by cosine similarity. Exact metadata filters first select matching rows and then use NumPy dot products over that subset. Vectors persist on disk. Restarting reconstructs FAISS without calling the model.
- **Orchestration** in `app/service.py` skips unchanged Drive IDs and versions, replaces changed documents and removes missing ones after a complete inventory. Failed replacements are excluded and retried next sync. Listing and embedding failures abort publication. The index builds inside the SQLite transaction before commit. A 128-entry in-memory LRU caches exact queries including filters and K. Publishing changes invalidates all entries. Overlapping stale queries return 409 so clients can retry.
- **Grounding** sends only retrieved passages above `MIN_SIMILARITY` (initially 0.45) to the chat model. The model returns passage numbers. The server resolves those against retrieved records and rejects invalid references and unsupported numeric literals. This reduces errors but cannot guarantee factual entailment. Tune the threshold against your documents.
- **API and UI** in `app/api/` and `app/static/` use one process and an in-process background task. Searches can use the last published snapshot during downloads. The UI exposes document filtering, progress and expandable citations.

## Verification

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m pytest -q
ruff check app tests
python -m app.check demo
```

The standard suite uses isolated data directories and simulated Drive/Ollama HTTP responses. It covers folder traversal, Google Doc export, batching, PDF parsing, retrieval, source checks, filtering, cache invalidation, rollbacks, deletion and error cases. The native FAISS test requires faiss-cpu. The opt-in live test uses the fictional files above and an isolated index.

```sh
LIVE_TEST=samples python -m pytest -q -m live
LIVE_TEST=drive python -m pytest -q -m live
python -m app.check drive
```

The last command prints actual responses and performs a second sync. It includes source excerpts, so run it on the dedicated test corpus. For a live demo, ask about payment processing, change the Google Doc to say **8 to 10 business days**, sync again and repeat the question. Expect one update, two skips and an uncached answer with the new timeframe. Restore the fixture afterwards.

## Docker on macOS

Start Ollama on the host and configure `.env` for Drive. Run `docker compose up --build`. Compose mounts the JSON key read-only, keeps the DB in a named volume and uses `host.docker.internal` for Ollama. The container user needs read access to the mounted key. If Docker cannot reach host Ollama or read the key, use the native launcher. Stop with `docker compose down`.

## Limits and operational notes

- Intended for a single trusted local user with one worker. Keep the API bound to localhost. It has no multi-user authentication or per-user access checks. All callers can read the indexed folder. Do not expose it publicly.
- A sync reflects a point in time. Removed permissions and edits take effect on a successful reconciliation. If the whole folder becomes inaccessible the previous local snapshot remains until cleared. Treat `data/` and Docker volumes as sensitive. Stop the app before removing a local database.
- Text-based PDFs, plain text and native Google Docs are supported. Image-only PDFs need OCR. Encrypted PDFs, Office binaries and shortcuts are outside scope. Downloads have a 20 MiB app limit and Google's export restrictions also apply.
- The inventory is scanned each sync. Only changed files are downloaded and embedded. A changed generation rebuilds the in-memory index, which suits a small folder. Jobs and answer caches are lost on restart. Changing the embedding model name uses a separate database. Force sync if replacing a model under its existing name.
- Use a recent Ollama release with structured JSON output. If a model is unavailable, check `ollama list` and `GET /health`. If Drive returns 403/404, verify API enablement, Viewer sharing and the folder ID. Credentials, databases and local environment files are excluded from version control.
