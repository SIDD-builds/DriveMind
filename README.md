# DriveMind

Ask questions about PDFs, Google Docs and text files in a Google Drive folder. Each answer links to the passages it used. Embeddings, generation and storage run locally.

## Setup

Install Python 3.11 and [Ollama](https://ollama.com/download). Enable the [Google Drive API](https://console.cloud.google.com/apis/library/drive.googleapis.com), create a **Desktop app** OAuth client and download its JSON outside the repository.

```sh
ollama pull nomic-embed-text
ollama pull llama3.2:3b
bash start-mac.command
```

On macOS, follow the prompts for the JSON and folder link. Sign in, open [DriveMind](http://127.0.0.1:8000) and click **Sync Google Drive**. To switch folders for this session, paste its link in the sidebar and sync again. The API accepts an optional JSON body with a `folder_url` field on `POST /sync-drive`. Restarting restores the folder configured in `.env`. Google requests read access to all Drive files. The connector only scans the selected folder tree.

On Linux, start Ollama, copy `.env.example` to `.env`, set `GOOGLE_APPLICATION_CREDENTIALS` and `DRIVE_FOLDER_ID`, then run `bash run.sh drive`. A service account also works if it has Viewer access to the folder.

Try the bundled files without Drive using `bash run.sh samples` with Ollama running. For a smoke test without models, `bash run.sh demo` returns matching excerpts.

## API

```sh
curl -X POST http://127.0.0.1:8000/sync-drive
curl http://127.0.0.1:8000/ask -H 'Content-Type: application/json' \
  -d '{"query":"What is our refund policy?"}'
```

Example from the initial Nimbus folder, with citations omitted for brevity.

```json
{
  "answer": "Customers may request a refund within 14 days of delivery. Items must be unused and in original packaging. Perishable goods and gift cards are not refundable. Approved refunds are paid to the original payment method within 7 working days. Restocking fee: none.",
  "sources": ["Refund_Policy.pdf"]
}
```

| Question | Answer | Source |
| --- | --- | --- |
| How many earned leaves does an intern get? | 6 | Leave_Policy |
| What is the hotel limit for grade G7 in a Tier 2 city? | INR 6400 | Travel_Expense_Policy.pdf, p. 1 |
| When are supplier deliveries? | Every Tuesday and Friday. | Supplier_Email.txt |
| What is our stock option policy? | I couldn't find enough information in the indexed documents to answer that. | None |

Use `doc_id` or `file_name` to filter an answer. For background sync, call `POST /sync-drive?background=true` and poll `GET /sync-status`. [API docs](http://127.0.0.1:8000/docs)

## Architecture

- **Sync** walks Drive subfolders, compares file IDs, names and versions, and removes deleted files. Google Docs export as DOCX to preserve tables. PDF pages without text use local OCR. Unreadable files appear in the sync result.
- **Index** splits text into overlapping passages of up to 1,400 characters, preserving page numbers. Ollama embeds batches with `nomic-embed-text`. SQLite stores text, metadata and vectors. FAISS handles cosine search.
- **Ask** ranks candidates using semantic similarity and matching terms, narrows table rows and sends the evidence to Llama 3.2. The API checks citations and numeric claims. Changes invalidate the answer cache.

## Nimbus test

Upload only the contents of `drive_upload` to a separate Drive folder. Convert both Word files to native Google Docs. The connector ignores raw DOCX files and skips folders named `Archive` and `Restricted`. This keeps old policies and HR-only records out of the index. It cannot enforce per-user permissions. Run on localhost only.

After the first sync, upload the revised refund PDF as a new version, rename the active SOP and trash the test leave Doc. Sync again. Check that the refund window changes from 14 to 10 days, the SOP citation uses its new name, and the deleted leave entitlement disappears.

## Tests

```sh
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
LIVE_TEST=samples .venv/bin/python -m pytest -q -m live
```

Keep `.env`, OAuth JSON, tokens and `data/` private. Desktop OAuth tokens live under `~/.config/drivemind`.
Run `.venv/bin/python -m app.check drive` for the eleven Nimbus queries against an isolated index.
