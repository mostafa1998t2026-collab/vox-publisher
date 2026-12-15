import io
import json
import secrets
import tempfile
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload, MediaInMemoryUpload, MediaIoBaseDownload

from app import db, vox_reader

DRIVE_FOLDER_MIME = "application/vnd.google-apps.folder"
UI_VIDEOS_NAME = "ui_videos.json"
CLOUD_STATE_NAME = "vox_cloud_state.json"
DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive.file"]
TOKEN_URI = "https://oauth2.googleapis.com/token"
AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"

_PENDING_DRIVE_STATES: Dict[str, str] = {}


def get_auth_url(settings: Dict[str, Any], redirect_uri: str) -> str:
    client_id = (settings.get("youtube_client_id") or "").strip()
    if not client_id:
        raise ValueError("يرجى إدخال Google Client ID في قسم يوتيوب أولاً.")

    state = "drive_" + secrets.token_urlsafe(24)
    _PENDING_DRIVE_STATES[state] = redirect_uri

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(DRIVE_SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "false",
        "state": state,
    }
    return f"{AUTH_URI}?{urllib.parse.urlencode(params)}"


def exchange_code(settings: Dict[str, Any], code: str, state: str, fallback_redirect_uri: str) -> Dict[str, Any]:
    client_id = (settings.get("youtube_client_id") or "").strip()
    client_secret = (settings.get("youtube_client_secret") or "").strip()
    if not client_id or not client_secret:
        raise ValueError("Google Client ID أو Client Secret غير مضبوط.")

    redirect_uri = _PENDING_DRIVE_STATES.pop(state, fallback_redirect_uri)

    resp = requests.post(
        TOKEN_URI,
        data={
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        },
        timeout=30,
    )
    data = resp.json()
    if resp.status_code != 200 or "access_token" not in data:
        raise RuntimeError(f"فشل ربط Google Drive: {data.get('error_description') or data}")

    token_payload = {
        "token": data["access_token"],
        "refresh_token": data.get("refresh_token", ""),
        "token_uri": TOKEN_URI,
        "client_id": client_id,
        "client_secret": client_secret,
        "scopes": DRIVE_SCOPES,
    }

    account_name = "Google Drive"
    try:
        creds = Credentials.from_authorized_user_info(token_payload, DRIVE_SCOPES)
        drv = build("drive", "v3", credentials=creds)
        about = drv.about().get(fields="user(displayName,emailAddress)").execute()
        u = about.get("user", {})
        account_name = u.get("emailAddress") or u.get("displayName") or account_name
    except Exception:
        pass

    db.save_oauth_token("google_drive", token_payload, account_name=account_name)
    return {"connected": True, "account_name": account_name}


def _load_drive_credentials(settings: Dict[str, Any]) -> Credentials:
    saved = db.get_oauth_token("google_drive")
    if not saved:
        raise RuntimeError("حساب Google Drive غير مربوط. اذهب إلى الإعدادات واضغط (ربط Google Drive).")

    token_info = dict(saved["token"])
    if settings.get("youtube_client_id"):
        token_info["client_id"] = settings["youtube_client_id"]
    if settings.get("youtube_client_secret"):
        token_info["client_secret"] = settings["youtube_client_secret"]

    creds = Credentials.from_authorized_user_info(token_info, DRIVE_SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(GoogleAuthRequest())
        token_info["token"] = creds.token
        db.save_oauth_token("google_drive", token_info, account_name=saved.get("account_name", ""))
    return creds


def _get_drive_service(settings: Dict[str, Any]):
    creds = _load_drive_credentials(settings)
    return build("drive", "v3", credentials=creds)


def get_or_create_folder(service, folder_name: str = "Vox Studio 3") -> str:
    safe_name = folder_name.replace("'", "\\'")
    q = f"name = '{safe_name}' and mimeType = '{DRIVE_FOLDER_MIME}' and trashed = false"
    res = service.files().list(q=q, fields="files(id, name)", pageSize=5).execute()
    files = res.get("files", [])
    if files:
        return files[0]["id"]

    meta = {"name": folder_name, "mimeType": DRIVE_FOLDER_MIME}
    created = service.files().create(body=meta, fields="id").execute()
    return created["id"]


def _list_folder_files(service, folder_id: str) -> Dict[str, Dict[str, Any]]:
    files_map: Dict[str, Dict[str, Any]] = {}
    page_token = None
    while True:
        res = (
            service.files()
            .list(
                q=f"'{folder_id}' in parents and trashed = false",
                fields="nextPageToken, files(id, name, size, modifiedTime, mimeType)",
                pageSize=200,
                pageToken=page_token,
            )
            .execute()
        )
        for f in res.get("files", []):
            files_map[f["name"]] = f
        page_token = res.get("nextPageToken")
        if not page_token:
            break
    return files_map


def _download_json(service, file_id: str) -> Any:
    req = service.files().get_media(fileId=file_id)
    buf = io.BytesIO()
    downloader = MediaIoBaseDownload(buf, req)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return json.loads(buf.getvalue().decode("utf-8"))


def _upload_or_update_json(service, folder_id: str, existing_id: Optional[str], data: Any, filename: str = UI_VIDEOS_NAME) -> str:
    raw = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    media = MediaInMemoryUpload(raw, mimetype="application/json", resumable=False)
    if existing_id:
        res = service.files().update(fileId=existing_id, media_body=media, fields="id").execute()
        return res["id"]
    meta = {"name": filename, "parents": [folder_id]}
    res = service.files().create(body=meta, media_body=media, fields="id").execute()
    return res["id"]


def save_cloud_state_to_drive(settings: Dict[str, Any], tokens: Dict[str, Any]) -> bool:
    """Saves latest OAuth tokens to vox_cloud_state.json on Google Drive so Render restarts never lose refreshed tokens."""
    try:
        folder_name = settings.get("drive_folder_name") or "Vox Studio 3"
        service = _get_drive_service(settings)
        folder_id = get_or_create_folder(service, folder_name)
        remote_files = _list_folder_files(service, folder_id)
        existing_id = remote_files[CLOUD_STATE_NAME]["id"] if CLOUD_STATE_NAME in remote_files else None
        _upload_or_update_json(service, folder_id, existing_id, {"oauth_tokens": tokens}, filename=CLOUD_STATE_NAME)
        return True
    except Exception as e:
        print(f"[Cloud State Save Error] {e}")
        return False


def load_cloud_state_from_drive(settings: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Loads persisted OAuth tokens from vox_cloud_state.json on Google Drive."""
    try:
        folder_name = settings.get("drive_folder_name") or "Vox Studio 3"
        service = _get_drive_service(settings)
        folder_id = get_or_create_folder(service, folder_name)
        remote_files = _list_folder_files(service, folder_id)
        if CLOUD_STATE_NAME not in remote_files:
            return None
        return _download_json(service, remote_files[CLOUD_STATE_NAME]["id"])
    except Exception as e:
        print(f"[Cloud State Load Error] {e}")
        return None


def sync_local_to_drive(local_vox_path: str, settings: Dict[str, Any]) -> Dict[str, Any]:
    """
    Uploads unpublished (or all missing) videos, thumbnails, and ui_videos.json
    from local Vox Studio 3 to the 'Vox Studio 3' folder in Google Drive.
    """
    folder_name = settings.get("drive_folder_name") or "Vox Studio 3"
    service = _get_drive_service(settings)
    folder_id = get_or_create_folder(service, folder_name)
    remote_files = _list_folder_files(service, folder_id)

    local_videos = vox_reader.load_vox_videos(local_vox_path)
    uploaded_videos: List[str] = []
    skipped_videos: List[str] = []

    # Merge remote published flags so we don't overwrite published=True set by cloud publisher
    remote_published: Dict[str, bool] = {}
    if UI_VIDEOS_NAME in remote_files:
        try:
            remote_meta = _download_json(service, remote_files[UI_VIDEOS_NAME]["id"])
            if isinstance(remote_meta, list):
                for item in remote_meta:
                    if item.get("file") and item.get("published"):
                        remote_published[item["file"]] = True
        except Exception:
            pass

    meta_to_save: List[Dict[str, Any]] = []
    for v in local_videos:
        fname = v["file"]
        is_pub = bool(v.get("vox_published") or remote_published.get(fname, False))

        meta_to_save.append(
            {
                "file": fname,
                "title": v["title"],
                "description": v["description"],
                "publish_youtube": v["publish_youtube"],
                "publish_tiktok": v["publish_tiktok"],
                "created": v["created"],
                "size_bytes": v["size_bytes"],
                "thumb_file": v["thumb_file"],
                "published": is_pub,
            }
        )

        # Only upload video files that are not already in Drive (and skip already-published old videos to save bandwidth)
        if fname in remote_files or is_pub:
            skipped_videos.append(fname)
            continue

        vp = Path(v["video_path"])
        if vp.exists():
            media = MediaFileUpload(str(vp), mimetype="video/mp4", resumable=True, chunksize=8 * 1024 * 1024)
            service.files().create(
                body={"name": fname, "parents": [folder_id]},
                media_body=media,
                fields="id",
            ).execute()
            uploaded_videos.append(fname)

        if v.get("thumb_file") and v["thumb_file"] not in remote_files and v.get("thumb_path"):
            tp = Path(v["thumb_path"])
            if tp.exists():
                t_media = MediaFileUpload(str(tp), mimetype="image/jpeg", resumable=False)
                service.files().create(
                    body={"name": v["thumb_file"], "parents": [folder_id]},
                    media_body=t_media,
                    fields="id",
                ).execute()

    existing_json_id = remote_files[UI_VIDEOS_NAME]["id"] if UI_VIDEOS_NAME in remote_files else None
    _upload_or_update_json(service, folder_id, existing_json_id, meta_to_save)

    return {
        "ok": True,
        "folder_name": folder_name,
        "folder_id": folder_id,
        "uploaded_count": len(uploaded_videos),
        "uploaded_files": uploaded_videos,
        "skipped_count": len(skipped_videos),
        "total_metadata": len(meta_to_save),
    }


def load_drive_videos(
    settings: Dict[str, Any],
    published_map: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    published_map = published_map or {}
    folder_name = settings.get("drive_folder_name") or "Vox Studio 3"
    service = _get_drive_service(settings)
    folder_id = get_or_create_folder(service, folder_name)
    remote_files = _list_folder_files(service, folder_id)

    raw_entries: List[Dict[str, Any]] = []
    if UI_VIDEOS_NAME in remote_files:
        try:
            data = _download_json(service, remote_files[UI_VIDEOS_NAME]["id"])
            if isinstance(data, list):
                raw_entries = data
        except Exception:
            raw_entries = []

    videos: List[Dict[str, Any]] = []
    for item in raw_entries:
        fname = item.get("file", "")
        if not fname or fname not in remote_files:
            continue
        rf = remote_files[fname]
        size_bytes = int(rf.get("size") or item.get("size_bytes") or 0)
        created_ts = int(item.get("created") or 0)
        thumb_name = item.get("thumb_file") or (Path(fname).stem + "_thumb.jpg")
        has_thumb = thumb_name in remote_files

        title = (item.get("title") or Path(fname).stem).strip()
        description = (item.get("description") or "").strip()
        publish_youtube = (item.get("publish_youtube") or description or title).strip()
        publish_tiktok = (item.get("publish_tiktok") or f"{title}\n{description}".strip()).strip()
        pub_status = published_map.get(fname, {})

        videos.append(
            {
                "file": fname,
                "video_path": "",
                "drive_file_id": rf["id"],
                "thumb_file": thumb_name if has_thumb else "",
                "thumb_path": "",
                "drive_thumb_id": remote_files[thumb_name]["id"] if has_thumb else "",
                "size_bytes": size_bytes,
                "size_mb": round(size_bytes / (1024 * 1024), 2),
                "created": created_ts,
                "created_str": datetime.fromtimestamp(created_ts).strftime("%Y-%m-%d %H:%M") if created_ts else "",
                "title": title,
                "description": description,
                "publish_youtube": publish_youtube,
                "publish_tiktok": publish_tiktok,
                "hashtags": vox_reader.extract_hashtags(f"{description} {publish_youtube} {publish_tiktok}"),
                "vox_published": bool(item.get("published", False)),
                "source": "google_drive",
                "published": {
                    "youtube": pub_status.get("youtube"),
                    "tiktok": pub_status.get("tiktok"),
                },
            }
        )

    videos.sort(key=lambda x: x["created"], reverse=True)
    return videos


def get_or_cache_drive_media(filename: str, settings: Dict[str, Any]) -> Optional[Path]:
    """Downloads a video or thumbnail from Google Drive to a local temp cache for UI preview."""
    safe_name = Path(filename).name
    cache_dir = Path(tempfile.gettempdir()) / "vox_media_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached_path = cache_dir / safe_name
    if cached_path.exists() and cached_path.stat().st_size > 0:
        return cached_path

    folder_name = settings.get("drive_folder_name") or "Vox Studio 3"
    service = _get_drive_service(settings)
    folder_id = get_or_create_folder(service, folder_name)
    remote_files = _list_folder_files(service, folder_id)
    if safe_name not in remote_files:
        return None

    req = service.files().get_media(fileId=remote_files[safe_name]["id"])
    with open(cached_path, "wb") as f:
        downloader = MediaIoBaseDownload(f, req, chunksize=8 * 1024 * 1024)
        done = False
        while not done:
            _, done = downloader.next_chunk()
    return cached_path


def download_drive_video_to_temp(video: Dict[str, Any], settings: Dict[str, Any]) -> Tuple[str, Optional[str]]:
    service = _get_drive_service(settings)
    tmp_dir = Path(tempfile.mkdtemp(prefix="vox_drive_"))
    video_out = tmp_dir / video["file"]

    req = service.files().get_media(fileId=video["drive_file_id"])
    with open(video_out, "wb") as f:
        downloader = MediaIoBaseDownload(f, req, chunksize=8 * 1024 * 1024)
        done = False
        while not done:
            _, done = downloader.next_chunk()

    thumb_out = None
    if video.get("drive_thumb_id") and video.get("thumb_file"):
        thumb_path = tmp_dir / video["thumb_file"]
        t_req = service.files().get_media(fileId=video["drive_thumb_id"])
        with open(thumb_path, "wb") as f:
            t_dl = MediaIoBaseDownload(f, t_req)
            done = False
            while not done:
                _, done = t_dl.next_chunk()
        thumb_out = str(thumb_path)

    return str(video_out), thumb_out


def set_drive_video_published(filename: str, published: bool, settings: Dict[str, Any]) -> bool:
    folder_name = settings.get("drive_folder_name") or "Vox Studio 3"
    service = _get_drive_service(settings)
    folder_id = get_or_create_folder(service, folder_name)
    remote_files = _list_folder_files(service, folder_id)
    if UI_VIDEOS_NAME not in remote_files:
        return False

    file_id = remote_files[UI_VIDEOS_NAME]["id"]
    data = _download_json(service, file_id)
    if not isinstance(data, list):
        return False
    updated = False
    for item in data:
        if item.get("file") == filename:
            item["published"] = bool(published)
            updated = True
            break
    if updated:
        _upload_or_update_json(service, folder_id, file_id, data)
    return updated
