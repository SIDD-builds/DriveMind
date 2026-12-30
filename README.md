# DriveMind

A FastAPI app for asking questions about PDFs, Google Docs and text files in a Google Drive folder. Each answer links back to the passages it used.

## Setup

Requires Python 3.11 and [Ollama](https://ollama.com/download). If Ollama isn't running, start `ollama serve` in a separate terminal.

```sh
ollama pull nomic-embed-text
ollama pull llama3.2:3b
cp -n .env.example .env
```

1. Enable the [Google Drive API](https://console.cloud.google.com/apis/library/drive.googleapis.com) and create a [service account](https://console.cloud.google.com/iam-admin/serviceaccounts). Save its JSON key outside the repo.
2. Share the Drive folder with the service account's email as **Viewer**.
3. Copy the ID after `/folders/` in the folder URL and set these values in `.env`.

```dotenv
DRIVE_FOLDER_ID=your_folder_id
GOOGLE_APPLICATION_CREDENTIALS=/absolute/path/to/reader.json
```

Run `bash run.sh drive` to install dependencies and start the server. Open [DriveMind](http://127.0.0.1:8000) and click **Sync Google Drive**, or use the API below.

To try the [sample files](sample_docs/) without Google credentials, run `bash run.sh samples`.

## API

```sh
curl -X POST http://127.0.0.1:8000/sync-drive

curl -X POST http://127.0.0.1:8000/ask \
  -H 'Content-Type: application/json' \
  -d '{"query":"How long do I have to request a refund?"}'
```

Expected response for `Refunds.pdf`, shortened for clarity.

```json
{
  "answer": "You can request a refund within 14 calendar days of delivery.",
  "sources": ["Refunds.pdf"]
}
```

| Sample question | Expected answer | Source |
| --- | --- | --- |
| When will my approved refund arrive? | Within 5 to 7 business days. | Payments.txt |
| Can I take 3 consecutive days of casual leave during probation? | Yes, with prior written approval from your reporting manager. | Leave.txt |

Filter questions by `doc_id` or `file_name`. For larger folders, use `POST /sync-drive?background=true` and poll `GET /sync-status`. See [Swagger UI](http://127.0.0.1:8000/docs) for all endpoints.

## Architecture

**Sync** compares Drive file versions, skips unchanged files and removes deleted ones. It splits text into chunks of up to 1,400 characters with up to 200 characters of overlap, keeping PDF pages separate. Ollama embeds chunks in batches. SQLite stores the text, metadata and vectors so FAISS can rebuild its index on restart.

**Ask** embeds the question, retrieves the closest passages and sends them to Llama 3.2. The API checks citation IDs against those passages and clears cached answers whenever the index changes.

## Tests

```sh
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

The default tests simulate Drive and Ollama. Run `.venv/bin/python -m app.check drive` to check a configured folder with live models.

Keep the server on localhost. It has no user authentication. Scanned PDFs require OCR.
