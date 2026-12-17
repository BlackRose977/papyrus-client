# Google Drive storage integration

Papyrus can connect a user's Google account to create a visible **Papyrus Library**
folder and manage files in that folder through the Google Drive API.

## Server configuration

The server uses the existing Google OAuth web-application client configuration:

- `GOOGLE_OAUTH_CLIENT_ID`
- `GOOGLE_OAUTH_CLIENT_SECRET`
- `PUBLIC_BASE_URL`

In the Google Cloud project, enable the Google Drive API and configure the OAuth consent
screen for the `drive.file` and `userinfo.email` scopes. Then register this additional
authorized redirect URI in the Google Cloud OAuth client:

```
<PUBLIC_BASE_URL>/v1/google-drive/callback
```

This is separate from the existing Papyrus sign-in callback. The OAuth flow requests
only `drive.file` (files created by Papyrus or explicitly opened with Papyrus) and
`userinfo.email`; it does not request blanket access to the user's Drive.

The refresh token is encrypted using Papyrus's configured `SECRET_KEY` before it is
persisted. Keep that key stable and protected: rotating it invalidates stored Drive
credentials and users will need to reconnect.

## API

All app-facing endpoints require a signed-in Papyrus account. The browser callback is
validated with a short-lived signed OAuth state token:

- `POST /v1/google-drive/connect` — body: `{"redirect_uri":"papyrus://auth/callback"}`
- `GET /v1/google-drive/callback` — Google OAuth callback (browser redirect)
- `GET /v1/google-drive/status` — connection and Google account email
- `DELETE /v1/google-drive/connection` — disconnect Papyrus; Drive files are retained
- `POST /v1/google-drive/files` — multipart upload using field `file` (forwarded to Google with resumable upload)
- `GET /v1/google-drive/files/{file_id}` — download a file in the Papyrus Library folder
- `DELETE /v1/google-drive/files/{file_id}` — delete a file in the Papyrus Library folder

The API checks the stored folder ID before downloading or deleting a file. Disconnecting
revokes and removes Papyrus's encrypted credentials but does not delete the user's Drive
folder or its contents.

When Drive is connected, new book and cover uploads in the authenticated Papyrus media
queue are sent to this folder automatically. Their Drive file IDs are stored in the
synced book metadata with a `gdrive_` prefix, so other devices can download them through
the same media-cache path. Deleting a book also deletes its associated Drive files.

## Current implementation boundary

The implementation includes server-side OAuth, encrypted credential persistence,
folder creation, file upload/download/delete, automatic upload-queue routing, synced
media-ID persistence, and Flutter connection settings. Existing files already stored
on Papyrus servers are not migrated automatically; newly uploaded files use Drive once
connected. The live Google OAuth flow requires a configured Google Cloud OAuth client
and an externally reachable HTTPS callback. Automated tests cover authorization
scope/state, credential encryption, upload-queue recovery, and media cleanup.
