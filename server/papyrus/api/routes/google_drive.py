"""Google Drive authorization and file operations."""

from typing import Annotated
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile, status
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from papyrus.api.deps import CurrentUserId
from papyrus.config import get_settings
from papyrus.core.database import get_db
from papyrus.core.rate_limit import get_authenticated_user_key, limiter
from papyrus.services import google_drive

router = APIRouter()
DBSession = Annotated[AsyncSession, Depends(get_db)]


class GoogleDriveAuthorizationRequest(BaseModel):
    redirect_uri: str


class GoogleDriveStatusResponse(BaseModel):
    connected: bool
    folder_name: str
    drive_email: str | None = None


class GoogleDriveFileResponse(BaseModel):
    id: str
    name: str
    mime_type: str | None = Field(default=None, alias="mimeType")
    size: str | None = None
    web_view_link: str | None = Field(default=None, alias="webViewLink")


def _callback_uri(request: Request) -> str:
    route = str(request.url_for("google_drive_callback"))
    public_base = get_settings().public_base_url
    if public_base is None:
        return route
    parts, base = urlsplit(route), urlsplit(public_base.rstrip("/"))
    return parts._replace(scheme=base.scheme, netloc=base.netloc).geturl()


@router.post("/connect", summary="Start Google Drive authorization", include_in_schema=False)
async def connect_google_drive(
    user_id: CurrentUserId, payload: GoogleDriveAuthorizationRequest, request: Request
) -> dict[str, str]:
    """Return a Google consent URL; the callback returns to the supplied app deep link."""
    return {"authorization_url": google_drive.build_authorization_url(
        user_id=user_id, redirect_uri=payload.redirect_uri, callback_uri=_callback_uri(request)
    )}


@router.get("/callback", name="google_drive_callback", include_in_schema=False)
async def google_drive_callback(
    request: Request, db: DBSession,
    code: str | None = Query(default=None), state: str | None = Query(default=None),
    error: str | None = Query(default=None),
) -> RedirectResponse:
    """Complete Google consent and return to the Papyrus app."""
    if not state:
        return RedirectResponse("papyrus://auth/callback?google_drive=error")
    if error or not code:
        return RedirectResponse(google_drive.authorization_redirect(state, "cancelled"))
    try:
        target = await google_drive.complete_authorization(db, code=code, state=state, callback_uri=_callback_uri(request))
    except google_drive.GoogleDriveError:
        return RedirectResponse(google_drive.authorization_redirect(state, "error"))
    return RedirectResponse(target)


@router.get("/status", response_model=GoogleDriveStatusResponse, include_in_schema=False)
async def get_google_drive_status(user_id: CurrentUserId, db: DBSession) -> GoogleDriveStatusResponse:
    connection = await google_drive.connection_status(db, user_id)
    return GoogleDriveStatusResponse(**connection)


@router.delete("/connection", status_code=status.HTTP_204_NO_CONTENT, include_in_schema=False)
async def disconnect_google_drive(user_id: CurrentUserId, db: DBSession) -> Response:
    await google_drive.disconnect(db, user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/files", response_model=GoogleDriveFileResponse, status_code=status.HTTP_201_CREATED, include_in_schema=False)
@limiter.limit(lambda: f"{get_settings().rate_limit_upload}/minute", key_func=get_authenticated_user_key)
async def upload_google_drive_file(
    request: Request, user_id: CurrentUserId, db: DBSession, file: Annotated[UploadFile, File()]
) -> GoogleDriveFileResponse:
    content = await file.read()
    result = await google_drive.upload_file(
        db, user_id, filename=file.filename or "book",
        content_type=file.content_type or "application/octet-stream", content=content,
    )
    return GoogleDriveFileResponse(**result)


@router.get("/files/{file_id}", include_in_schema=False)
async def download_google_drive_file(user_id: CurrentUserId, db: DBSession, file_id: str) -> Response:
    content, filename = await google_drive.download_file(db, user_id, file_id)
    safe_filename = quote(filename, safe="")
    return Response(content=content, media_type="application/octet-stream",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{safe_filename}"})


@router.delete("/files/{file_id}", status_code=status.HTTP_204_NO_CONTENT, include_in_schema=False)
async def delete_google_drive_file(user_id: CurrentUserId, db: DBSession, file_id: str) -> Response:
    await google_drive.delete_file(db, user_id, file_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
