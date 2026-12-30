"""Run the API in-process with an isolated index and print the actual responses."""

import json
import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from app.api.main import create_app
from app.config import Settings
from app.service import Knowledge

QUESTIONS = [
    "What is our refund policy?",
    "How long do approved refunds take?",
    "Can I take 3 days of casual leave during probation?",
    "What is the CEO salary?",
]


async def verify(mode):
    with TemporaryDirectory() as directory:
        cfg = replace(Settings.env(), mode=mode, data=Path(directory))
        app = create_app(Knowledge(cfg))
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:

            async def call(path, body=None):
                response = await client.post(path, json=body)
                if response.is_error:
                    raise SystemExit(response.json()["detail"])
                return response.json()

            first = await call("/sync-drive")
            if not first["chunks"] or first["failed"]:
                raise SystemExit(f"Check the configured folder and its documents. {first}")
            results = []
            for question in QUESTIONS:
                results.append(
                    {"query": question, "response": await call("/ask", {"query": question})}
                )
            second = await call("/sync-drive")
            if second["skipped"] != first["total"]:
                raise SystemExit("The folder changed between syncs or a document failed.")
            return {
                "mode": mode,
                "indexed": first["added"],
                "unchanged_on_resync": second["skipped"],
                "examples": results,
            }


if __name__ == "__main__":
    import asyncio

    if len(sys.argv) != 2 or sys.argv[1] not in ("drive", "samples", "demo"):
        raise SystemExit("Usage: python -m app.check drive|samples|demo")
    print(json.dumps(asyncio.run(verify(sys.argv[1])), indent=2, ensure_ascii=False))
