"""Local desktop sign-in. Only the CLI opens a browser, never an HTTP request."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from app.config import ROOT, AppError

SCOPE = "https://www.googleapis.com/auth/drive.readonly"
TOKEN_URI = "https://oauth2.googleapis.com/token"


def credential_type(info):
    if not isinstance(info, dict):
        raise ValueError("Expected Google JSON")
    client = info.get("installed")
    if isinstance(client, dict) and client.get("client_id") and client.get("client_secret"):
        if client.get("token_uri") == TOKEN_URI and client.get("auth_uri") in {
            "https://accounts.google.com/o/oauth2/auth",
            "https://accounts.google.com/o/oauth2/v2/auth",
        }:
            return "desktop"
    if (
        info.get("type") == "service_account"
        and info.get("private_key")
        and info.get("client_email")
        and info.get("token_uri") == TOKEN_URI
    ):
        return "service_account"
    raise ValueError("Use the original Google Desktop app or service account JSON.")


def token_path(client_id):
    import hashlib

    name = hashlib.sha256(client_id.encode()).hexdigest()[:24]
    return Path.home() / ".config" / "drivemind" / f"{name}.json"


def save_token(path, text):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.resolve().is_relative_to(ROOT):
        raise AppError("Keep Google tokens outside the project directory.")
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        tmp.write(text)
    os.replace(tmp.name, path)


def desktop_credentials(info, *, interactive):
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    client_id = info["installed"]["client_id"]
    path = token_path(client_id)
    if path.is_file():
        saved = json.loads(path.read_text())
        if saved.get("client_id") == client_id and saved.get("scopes") == [SCOPE]:
            creds = Credentials.from_authorized_user_info(saved, scopes=[SCOPE])
            if creds.valid:
                return creds
            try:
                creds.refresh(Request())
            except RefreshError:
                pass
            else:
                # A read-only token mount can still refresh credentials in memory.
                try:
                    save_token(path, creds.to_json())
                except PermissionError:
                    pass
                return creds
    if not interactive:
        raise AppError("Google sign-in required. Run bash run.sh drive from your terminal.")
    print(
        "Sign in with the account that owns the demo folder. Google requests read access to all Drive files. DriveMind only syncs the configured folder."
    )
    flow = InstalledAppFlow.from_client_config(
        info, scopes=[SCOPE], autogenerate_code_verifier=True
    )
    creds = flow.run_local_server(
        host="127.0.0.1",
        port=0,
        timeout_seconds=300,
        prompt="select_account consent",
        access_type="offline",
        success_message="DriveMind received the Google response. Return to Terminal.",
    )
    if not creds.refresh_token or (creds.granted_scopes and SCOPE not in creds.granted_scopes):
        raise AppError("Drive read access was not granted.")
    save_token(path, creds.to_json())
    return creds
