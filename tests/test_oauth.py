import json
from unittest.mock import patch

import pytest

from app.config import AppError, Settings
from app.connectors.drive import authorize
from app.connectors.oauth import SCOPE, TOKEN_URI, credential_type, save_token

CLIENT = {
    "installed": {
        "client_id": "test-only",
        "client_secret": "test-only",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": TOKEN_URI,
    }
}


def test_desktop_config():
    assert credential_type(CLIENT) == "desktop"
    for key in ["auth_uri", "token_uri"]:
        with pytest.raises(ValueError):
            credential_type({"installed": CLIENT["installed"] | {key: "https://invalid.example/"}})


def test_token_privacy(tmp_path):
    path = tmp_path / "private" / "token.json"
    save_token(path, "first")
    save_token(path, "replacement")
    assert not path.stat().st_mode & 0o077
    assert path.read_text() == "replacement"


def test_api_does_not_open_browser(tmp_path, monkeypatch):
    pytest.importorskip("google_auth_oauthlib")
    path = tmp_path / "client.json"
    path.write_text(json.dumps(CLIENT))
    monkeypatch.setattr("app.connectors.oauth.token_path", lambda _: tmp_path / "token.json")
    with patch("google_auth_oauthlib.flow.InstalledAppFlow.run_local_server") as browser:
        with pytest.raises(AppError, match="sign-in required"):
            authorize(Settings(folder="demo", key=str(path)))
        browser.assert_not_called()


def test_desktop_login_and_reuse(tmp_path, monkeypatch):
    pytest.importorskip("google_auth_oauthlib")
    from datetime import datetime, timedelta, timezone

    from google.oauth2.credentials import Credentials

    path = tmp_path / "client.json"
    path.write_text(json.dumps(CLIENT))
    token = tmp_path / "token.json"
    monkeypatch.setattr("app.connectors.oauth.token_path", lambda _: token)
    cfg = Settings(folder="demo", key=str(path))
    with patch("google_auth_oauthlib.flow.InstalledAppFlow.run_local_server") as browser:
        browser.return_value = Credentials(
            "test",
            refresh_token="test",
            client_id="test-only",
            client_secret="test-only",
            token_uri=TOKEN_URI,
            scopes=[SCOPE],
            expiry=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=55),
        )
        with authorize(cfg, interactive=True) as session:
            assert session.credentials.token == "test"
        with authorize(cfg) as session:
            assert session.credentials.scopes == [SCOPE]
        assert browser.call_count == 1
        assert browser.call_args.kwargs["host"] == "127.0.0.1"
