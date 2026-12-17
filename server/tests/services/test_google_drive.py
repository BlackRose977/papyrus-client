from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import httpx

from papyrus.core.security import decode_state_token, decrypt_secret_payload, encrypt_secret_payload
from papyrus.services import google_drive, media as media_service


def test_google_drive_authorization_uses_drive_file_scope(monkeypatch) -> None:
    user_id = uuid4()
    monkeypatch.setattr(google_drive, "_credentials", lambda: ("client-id", "client-secret"))
    monkeypatch.setattr(google_drive, "_validate_oauth_redirect_uri", lambda uri: None)

    authorization_url = google_drive.build_authorization_url(
        user_id=user_id,
        redirect_uri="papyrus://auth/callback",
        callback_uri="https://papyrus.example/v1/google-drive/callback",
    )
    query = parse_qs(urlparse(authorization_url).query)
    state = decode_state_token(query["state"][0])

    assert query["client_id"] == ["client-id"]
    assert "https://www.googleapis.com/auth/drive.file" in query["scope"][0]
    assert "https://www.googleapis.com/auth/drive" not in query["scope"][0].split()
    assert query["access_type"] == ["offline"]
    assert state is not None
    assert state["purpose"] == "google_drive"
    assert state["sub"] == str(user_id)
    assert state["redirect_uri"] == "papyrus://auth/callback"


def test_drive_refresh_credentials_are_encrypted_at_rest() -> None:
    credentials = {"access_token": "access", "refresh_token": "refresh", "expires_at": "123456"}

    encrypted = encrypt_secret_payload(credentials)

    assert "refresh" not in encrypted
    assert decrypt_secret_payload(encrypted) == credentials


async def test_google_drive_upload_uses_resumable_protocol(monkeypatch) -> None:
    calls: list[tuple[str, str, dict[str, object]]] = []

    async def fake_connection(session, user_id):
        return SimpleNamespace(folder_id="folder-id"), {"access_token": "access"}

    async def fake_request(method, url, *, token, **kwargs):
        calls.append((method, url, kwargs))
        if method == "POST":
            return httpx.Response(200, headers={"Location": "https://www.googleapis.com/upload/session"})
        return httpx.Response(
            200,
            json={"id": "drive-file-id", "name": "book.epub", "mimeType": "application/epub+zip"},
        )

    monkeypatch.setattr(google_drive, "_connection", fake_connection)
    monkeypatch.setattr(google_drive, "_google_request", fake_request)

    result = await google_drive.upload_file(
        None,
        uuid4(),
        filename="book.epub",
        content_type="application/epub+zip",
        content=b"ebook bytes",
    )

    assert result["id"] == "drive-file-id"
    assert calls[0][0] == "POST"
    assert "uploadType=resumable" in calls[0][1]
    assert calls[0][2]["json"]["parents"] == ["folder-id"]
    assert calls[0][2]["headers"]["X-Upload-Content-Length"] == str(len(b"ebook bytes"))
    assert calls[1][0] == "PUT"
    assert calls[1][2]["content"] == b"ebook bytes"

async def test_synced_media_reference_accepts_valid_drive_file_id() -> None:
    drive_id = "gdrive_AbCdEf_123-xyz"

    result = await media_service.validate_media_reference(
        None,
        uuid4(),
        uuid4(),
        drive_id,
        field_name="file_media_id",
        expected_kind="book_file",
    )

    assert result == drive_id
