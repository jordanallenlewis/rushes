"""YouTube uploader (google-api-python-client, Apache-2.0). Private by default, always explicit, always read back.

YouTube changed its default in 2026-11: an upload that omits status.privacyStatus is now PUBLIC. So this module never
omits it: build_body() always sets it (default "private"), refuses "public" unless the caller passes confirm_public=True,
and upload() re-reads the video's status after the insert and raises if it differs from what was requested.

Credentials: an OAuth client file of your own Google Cloud project (env RUSHES_YOUTUBE_CLIENT_SECRETS) and a cached
token (env RUSHES_YOUTUBE_TOKEN, default ~/.config/rushes/youtube-token.json). Nothing is stored in profiles.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ..languages import tag

PRIVACY = ("private", "unlisted", "public")
THUMB_MAX_BYTES = 2 * 1024 * 1024  # YouTube refuses a custom thumbnail over 2 MB
THUMB_UPLOAD_SIZE = (1280, 720)  # YouTube's recommended size; a 4K thumbnail is shrunk to this for the upload
SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"]


class PublishError(Exception):
    pass


def thumbnail_for_upload(path: Path | str, scratch: Path | str) -> Path:
    """The thumbnail file to send: ``path`` itself when it fits YouTube's 2 MB limit, else a 1280x720 JPEG copy in
    ``scratch`` (a 3840x2160 thumbnail stays the archived original; only the upload is shrunk)."""
    path = Path(path)
    if path.stat().st_size <= THUMB_MAX_BYTES:
        return path
    from PIL import Image  # noqa: PLC0415

    image = Image.open(path).convert("RGB")
    image.thumbnail(THUMB_UPLOAD_SIZE, Image.Resampling.LANCZOS)
    out = Path(scratch) / f"{path.stem}-upload.jpg"
    for quality in (92, 85, 75, 60):
        image.save(out, quality=quality, subsampling=0 if quality >= 85 else 2)
        if out.stat().st_size <= THUMB_MAX_BYTES:
            return out
    raise PublishError(f"thumbnail {path} stays over 2 MB even at 1280x720")


def build_body(meta: dict, privacy: str | None = None, confirm_public: bool = False) -> tuple[dict, str]:
    """The videos.insert body and its `part` string. privacyStatus is ALWAYS present."""
    status = dict(meta.get("status") or {})
    want = privacy or status.get("privacyStatus") or "private"
    if want not in PRIVACY:
        raise PublishError(f"privacy must be one of {PRIVACY}, got {want!r}")
    if want == "public" and not confirm_public:
        raise PublishError("refusing a public upload without explicit confirmation (pass --confirm-public)")
    if status.get("publishAt") and want != "private":
        raise PublishError("publishAt (scheduled publish) only works with privacy private")
    status["privacyStatus"] = want
    status.setdefault("selfDeclaredMadeForKids", False)
    sn = meta.get("snippet") or {}
    if "captionLanguage" in meta and any(
        not tag(value) or value in ("und", "mul", "zxx")
        for value in (meta["captionLanguage"], sn.get("defaultLanguage"), sn.get("defaultAudioLanguage"))
    ):
        raise PublishError("Choose the speech language and regenerate the upload details before publishing.")
    for k in ("title", "description"):
        if "<" in sn.get(k, "") or ">" in sn.get(k, ""):
            raise PublishError(f"snippet.{k} contains < or >")
    if not sn.get("title"):
        raise PublishError("snippet.title is empty")
    body: dict[str, Any] = {"snippet": sn, "status": status}
    parts = ["snippet", "status"]
    ppd = meta.get("paidProductPlacementDetails")
    body["paidProductPlacementDetails"] = {"hasPaidProductPlacement": bool((ppd or {}).get("hasPaidProductPlacement", False))}
    parts.append("paidProductPlacementDetails")
    return body, ",".join(parts)


def _service() -> Any:
    try:
        from google.auth.transport.requests import Request  # noqa: PLC0415
        from google.oauth2.credentials import Credentials  # noqa: PLC0415
        from google_auth_oauthlib.flow import InstalledAppFlow  # noqa: PLC0415
        from googleapiclient.discovery import build  # noqa: PLC0415
    except ImportError as e:
        raise PublishError('publishing needs: pip install "rushes[publish]"') from e
    secrets = os.environ.get("RUSHES_YOUTUBE_CLIENT_SECRETS")
    tok = Path(os.environ.get("RUSHES_YOUTUBE_TOKEN", Path.home() / ".config" / "rushes" / "youtube-token.json"))
    creds = Credentials.from_authorized_user_file(str(tok), SCOPES) if tok.exists() else None
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    if not creds or not creds.valid:
        if not secrets or not Path(secrets).exists():
            raise PublishError("set RUSHES_YOUTUBE_CLIENT_SECRETS to your OAuth client JSON (see docs/stages/publish.md)")
        creds = InstalledAppFlow.from_client_secrets_file(secrets, SCOPES).run_local_server(port=0, open_browser=False)
        tok.parent.mkdir(parents=True, exist_ok=True)
        from ..lan import _write_private  # noqa: PLC0415

        _write_private(tok, creds.to_json().encode())  # 0600 from the first byte
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def read_privacy(yt: Any, video_id: str) -> str:
    r = yt.videos().list(part="status", id=video_id).execute()
    items = r.get("items") or []
    return items[0]["status"]["privacyStatus"] if items else "unknown"


def upload(meta: dict, privacy: str | None = None, confirm_public: bool = False, service: Any = None) -> dict:
    body, part = build_body(meta, privacy, confirm_public)
    if not isinstance(body["status"].get("containsSyntheticMedia"), bool):  # never sent as a silent no
        raise PublishError("it is not known whether the video has generated media: set publish.synthetic_media to true or false")
    video = Path(meta["video"])
    if not video.exists():
        raise PublishError(f"video not found: {video}")
    yt = service or _service()
    from googleapiclient.http import MediaFileUpload  # noqa: PLC0415

    req = yt.videos().insert(part=part, body=body, media_body=MediaFileUpload(str(video), chunksize=8 << 20, resumable=True))
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    vid = resp["id"]
    got = read_privacy(yt, vid)
    out = {"video_id": vid, "requested": body["status"]["privacyStatus"], "read_back": got}
    if got != body["status"]["privacyStatus"]:
        raise PublishError(
            f"privacy mismatch after upload: requested {out['requested']}, YouTube reports {got} (video {vid}). Fix it in Studio now."
        )
    thumb = meta.get("thumbnail")
    if thumb and Path(thumb).exists():
        import tempfile  # noqa: PLC0415

        with tempfile.TemporaryDirectory(prefix="rushes-thumb-") as scratch:
            upload_thumb = thumbnail_for_upload(thumb, scratch)
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(upload_thumb))).execute()
    cap = meta.get("captions")
    if cap and Path(cap).exists():
        yt.captions().insert(
            part="snippet",
            body={
                "snippet": {
                    "videoId": vid,
                    "language": meta.get("captionLanguage")
                    or body["snippet"].get("defaultAudioLanguage")
                    or body["snippet"].get("defaultLanguage", "en"),
                    "name": "",
                }
            },
            media_body=MediaFileUpload(cap),
        ).execute()
    if meta.get("playlist"):
        yt.playlistItems().insert(
            part="snippet",
            body={"snippet": {"playlistId": meta["playlist"], "resourceId": {"kind": "youtube#video", "videoId": vid}}},
        ).execute()
    return out
