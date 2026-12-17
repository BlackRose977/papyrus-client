"""Google Drive integration using the least-privilege drive.file scope."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlencode, urlsplit
from uuid import UUID

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from papyrus.config import get_settings
from papyrus.core.security import create_state_token, decrypt_secret_payload, encrypt_secret_payload
from papyrus.models.google_drive import GoogleDriveConnection
from papyrus.services.auth._core import _build_redirect_uri
from papyrus.services.auth.google import _validate_oauth_redirect_uri

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
DRIVE_API = "https://www.googleapis.com/drive/v3"
DRIVE_UPLOAD_API = "https://www.googleapis.com/upload/drive/v3"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"


class GoogleDriveError(HTTPException):
    """A safe, user-facing Google Drive operation error."""

    def __init__(self, message: str) -> None:
        super().__init__(status_code=502, detail={"code": "GOOGLE_DRIVE_ERROR", "message": message})


def _credentials() -> tuple[str, str]:
    settings = get_settings()
    if not settings.google_oauth_client_id or not settings.google_oauth_client_secret:
        raise GoogleDriveError("Google Drive is not configured on this Papyrus server.")
    return settings.google_oauth_client_id, settings.google_oauth_client_secret


def build_authorization_url(*, user_id: UUID, redirect_uri: str, callback_uri: str) -> str:
    _validate_oauth_redirect_uri(redirect_uri)
    client_id, _ = _credentials()
    state = create_state_token(
        {"purpose": "google_drive", "sub": str(user_id), "redirect_uri": redirect_uri, "callback_uri": callback_uri},
        timedelta(minutes=10),
    )
    return GOOGLE_AUTH_URL + "?" + urlencode({
        "client_id": client_id,
        "redirect_uri": callback_uri,
        "response_type": "code",
        "scope": DRIVE_SCOPE + " https://www.googleapis.com/auth/userinfo.email",
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "true",
        "state": state,
    })


async def _google_request(method: str, url: str, *, token: str, **kwargs: Any) -> httpx.Response:
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"Bearer {token}"
    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.request(method, url, headers=headers, **kwargs)
    if response.status_code >= 400:
        try:
            error = response.json().get("error", {})
            message = error.get("message", "Google Drive request failed")
            reasons = {item.get("reason") for item in error.get("errors", []) if isinstance(item, dict)}
        except (ValueError, AttributeError):
            message = "Google Drive request failed"
            reasons = set()
        if "storageQuotaExceeded" in reasons:
            raise HTTPException(
                status_code=409,
                detail={"code": "STORAGE_FULL", "message": "Google Drive storage is full."},
            )
        raise GoogleDriveError(str(message)[:300])
    return response


async def _exchange_code(code: str, callback_uri: str) -> dict[str, Any]:
    client_id, client_secret = _credentials()
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(GOOGLE_TOKEN_URL, data={
            "code": code, "client_id": client_id, "client_secret": client_secret,
            "redirect_uri": callback_uri, "grant_type": "authorization_code",
        })
    if response.status_code >= 400:
        raise GoogleDriveError("Google authorization could not be completed.")
    return response.json()


async def _refresh_credentials(credentials: dict[str, str]) -> dict[str, str]:
    expires_at = int(credentials.get("expires_at", "0"))
    if expires_at > int(datetime.now(UTC).timestamp()) + 60:
        return credentials
    client_id, client_secret = _credentials()
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(GOOGLE_TOKEN_URL, data={
            "client_id": client_id, "client_secret": client_secret,
            "refresh_token": credentials["refresh_token"], "grant_type": "refresh_token",
        })
    if response.status_code >= 400:
        raise GoogleDriveError("Google Drive authorization expired. Please reconnect your account.")
    payload = response.json()
    credentials["access_token"] = payload["access_token"]
    credentials["expires_at"] = str(int(datetime.now(UTC).timestamp()) + int(payload.get("expires_in", 3600)))
    return credentials


async def _drive_email(access_token: str) -> str | None:
    response = await _google_request("GET", "https://www.googleapis.com/oauth2/v2/userinfo", token=access_token)
    return response.json().get("email")


async def _ensure_library_folder(access_token: str) -> str:
    query = urlencode({
        "q": "name = 'Papyrus Library' and mimeType = 'application/vnd.google-apps.folder' and trashed = false",
        "spaces": "drive", "fields": "files(id,name)", "pageSize": 10,
    })
    result = await _google_request("GET", f"{DRIVE_API}/files?{query}", token=access_token)
    folders = result.json().get("files", [])
    if folders:
        return folders[0]["id"]
    created = await _google_request("POST", f"{DRIVE_API}/files?fields=id", token=access_token,
        json={"name": "Papyrus Library", "mimeType": "application/vnd.google-apps.folder"})
    return created.json()["id"]


def authorization_redirect(state: str, result: str) -> str:
    from papyrus.core.security import decode_state_token

    payload = decode_state_token(state)
    if not payload or payload.get("purpose") != "google_drive" or not isinstance(payload.get("redirect_uri"), str):
        return "papyrus://auth/callback?google_drive=error"
    try:
        _validate_oauth_redirect_uri(payload["redirect_uri"])
    except Exception:
        return "papyrus://auth/callback?google_drive=error"
    return _build_redirect_uri(payload["redirect_uri"], {"google_drive": result})


async def complete_authorization(
    session: AsyncSession, *, code: str, state: str, callback_uri: str
) -> str:
    from papyrus.core.security import decode_state_token

    payload = decode_state_token(state)
    if not payload or payload.get("purpose") != "google_drive" or payload.get("callback_uri") != callback_uri:
        raise GoogleDriveError("Google Drive authorization state is invalid or expired.")
    try:
        user_id = UUID(payload["sub"])
        redirect_uri = payload["redirect_uri"]
    except (ValueError, KeyError, TypeError) as exc:
        raise GoogleDriveError("Google Drive authorization state is invalid.") from exc

    token_data = await _exchange_code(code, callback_uri)
    access_token = token_data.get("access_token")
    refresh_token = token_data.get("refresh_token")
    if not access_token or not refresh_token:
        raise GoogleDriveError("Google did not return offline access. Please retry and grant access.")
    credentials = {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_at": str(int(datetime.now(UTC).timestamp()) + int(token_data.get("expires_in", 3600))),
    }
    folder_id = await _ensure_library_folder(access_token)
    email = await _drive_email(access_token)
    existing = await session.get(GoogleDriveConnection, user_id)
    values = {"encrypted_credentials": encrypt_secret_payload(credentials), "folder_id": folder_id, "drive_email": email}
    if existing is None:
        session.add(GoogleDriveConnection(user_id=user_id, **values))
    else:
        for key, value in values.items():
            setattr(existing, key, value)
    await session.commit()
    return _build_redirect_uri(redirect_uri, {"google_drive": "connected"})


async def _connection(session: AsyncSession, user_id: UUID) -> tuple[GoogleDriveConnection, dict[str, str]]:
    result = await session.execute(select(GoogleDriveConnection).where(GoogleDriveConnection.user_id == user_id))
    connection = result.scalar_one_or_none()
    if connection is None:
        raise GoogleDriveError("Google Drive is not connected.")
    credentials = decrypt_secret_payload(connection.encrypted_credentials)
    credentials = await _refresh_credentials(credentials)
    connection.encrypted_credentials = encrypt_secret_payload(credentials)
    await session.commit()
    return connection, credentials


async def connection_status(session: AsyncSession, user_id: UUID) -> dict[str, Any]:
    result = await session.execute(select(GoogleDriveConnection).where(GoogleDriveConnection.user_id == user_id))
    connection = result.scalar_one_or_none()
    if connection is None:
        return {"connected": False, "folder_name": "Papyrus Library", "drive_email": None}
    credentials = await _refresh_credentials(decrypt_secret_payload(connection.encrypted_credentials))
    connection.encrypted_credentials = encrypt_secret_payload(credentials)
    await session.commit()
    return {"connected": True, "folder_name": "Papyrus Library", "drive_email": connection.drive_email}


async def disconnect(session: AsyncSession, user_id: UUID) -> None:
    connection = await session.get(GoogleDriveConnection, user_id)
    if connection is not None:
        credentials = decrypt_secret_payload(connection.encrypted_credentials)
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                await client.post(
                    "https://oauth2.googleapis.com/revoke",
                    data={"token": credentials["refresh_token"]},
                )
        except httpx.HTTPError:
            # Local disconnect must remain possible when Google's revocation endpoint is unavailable.
            pass
        await session.delete(connection)
        await session.commit()


async def upload_file(
    session: AsyncSession, user_id: UUID, *, filename: str, content_type: str, content: bytes
) -> dict[str, Any]:
    connection, credentials = await _connection(session, user_id)
    metadata = {"name": filename, "parents": [connection.folder_id]}
    session_response = await _google_request(
        "POST",
        f"{DRIVE_UPLOAD_API}/files?uploadType=resumable&fields=id,name,mimeType,size,webViewLink",
        token=credentials["access_token"],
        json=metadata,
        headers={
            "X-Upload-Content-Type": content_type,
            "X-Upload-Content-Length": str(len(content)),
        },
    )
    upload_url = session_response.headers.get("Location")
    if not upload_url:
        raise GoogleDriveError("Google Drive did not return an upload session.")
    upload_target = urlsplit(upload_url)
    if upload_target.scheme != "https" or upload_target.hostname != "www.googleapis.com":
        raise GoogleDriveError("Google Drive returned an invalid upload session URL.")
    response = await _google_request(
        "PUT",
        upload_url,
        token=credentials["access_token"],
        content=content,
        headers={"Content-Type": content_type},
    )
    return response.json()


async def download_file(session: AsyncSession, user_id: UUID, file_id: str) -> tuple[bytes, str]:
    connection, credentials = await _connection(session, user_id)
    metadata = await _google_request("GET", f"{DRIVE_API}/files/{quote(file_id, safe='')}?fields=id,name,mimeType,parents",
        token=credentials["access_token"])
    if connection.folder_id not in metadata.json().get("parents", []):
        raise GoogleDriveError("This file is not in your Papyrus Library folder.")
    response = await _google_request("GET", f"{DRIVE_API}/files/{quote(file_id, safe='')}?alt=media", token=credentials["access_token"])
    return response.content, metadata.json().get("name", "book")


async def delete_file(session: AsyncSession, user_id: UUID, file_id: str) -> None:
    connection, credentials = await _connection(session, user_id)
    metadata = await _google_request("GET", f"{DRIVE_API}/files/{quote(file_id, safe='')}?fields=id,parents",
        token=credentials["access_token"])
    if connection.folder_id not in metadata.json().get("parents", []):
        raise GoogleDriveError("This file is not in your Papyrus Library folder.")
    await _google_request("DELETE", f"{DRIVE_API}/files/{quote(file_id, safe='')}", token=credentials["access_token"])
