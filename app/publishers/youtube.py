import os
import secrets
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from app import db

YOUTUBE_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]
TOKEN_URI = "https://oauth2.googleapis.com/token"
AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"

# In-memory state store for OAuth CSRF validation
_PENDING_STATES: Dict[str, str] = {}


def get_auth_url(settings: Dict[str, Any], redirect_uri: str) -> str:
    client_id = (settings.get("youtube_client_id") or "").strip()
    if not client_id:
        raise ValueError("يرجى إدخال YouTube Client ID في الإعدادات أولاً.")

    state = secrets.token_urlsafe(24)
    _PENDING_STATES[state] = redirect_uri

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(YOUTUBE_SCOPES),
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
        raise ValueError("YouTube Client ID أو Client Secret غير مضبوط.")

    redirect_uri = _PENDING_STATES.pop(state, fallback_redirect_uri)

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
        raise RuntimeError(f"فشل ربط يوتيوب: {data.get('error_description') or data}")

    token_payload = {
        "token": data["access_token"],
        "refresh_token": data.get("refresh_token", ""),
        "token_uri": TOKEN_URI,
        "client_id": client_id,
        "client_secret": client_secret,
        "scopes": YOUTUBE_SCOPES,
    }

    account_name = "YouTube Channel"
    try:
        creds = Credentials.from_authorized_user_info(token_payload, YOUTUBE_SCOPES)
        yt = build("youtube", "v3", credentials=creds)
        ch = yt.channels().list(part="snippet", mine=True).execute()
        items = ch.get("items", [])
        if items:
            account_name = items[0]["snippet"].get("title", account_name)
    except Exception:
        pass

    db.save_oauth_token("youtube", token_payload, account_name=account_name)
    return {"connected": True, "account_name": account_name}


def _load_credentials(settings: Dict[str, Any]) -> Credentials:
    saved = db.get_oauth_token("youtube")
    if not saved:
        raise RuntimeError("حساب يوتيوب غير مربوط. اذهب إلى الإعدادات واضغط (ربط حساب يوتيوب).")

    token_info = dict(saved["token"])
    # Ensure latest client_id/secret from settings if updated
    if settings.get("youtube_client_id"):
        token_info["client_id"] = settings["youtube_client_id"]
    if settings.get("youtube_client_secret"):
        token_info["client_secret"] = settings["youtube_client_secret"]

    creds = Credentials.from_authorized_user_info(token_info, YOUTUBE_SCOPES)
    if creds.expired and creds.refresh_token:
        creds.refresh(GoogleAuthRequest())
        token_info["token"] = creds.token
        db.save_oauth_token("youtube", token_info, account_name=saved.get("account_name", ""))
    return creds


def publish_video(
    video_path: str,
    title: str,
    description: str,
    tags: List[str],
    thumb_path: Optional[str],
    settings: Dict[str, Any],
    dry_run: bool = False,
) -> Dict[str, Any]:
    vp = Path(video_path)
    if not vp.exists():
        raise FileNotFoundError(f"ملف الفيديو غير موجود: {video_path}")

    safe_title = (title or vp.stem).strip()[:100]
    safe_desc = (description or "").strip()[:5000]
    privacy = settings.get("youtube_privacy", "public")
    category_id = str(settings.get("youtube_category_id", "27"))

    body = {
        "snippet": {
            "title": safe_title,
            "description": safe_desc,
            "tags": tags[:30],
            "categoryId": category_id,
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
        },
    }

    if dry_run:
        size_mb = round(vp.stat().st_size / (1024 * 1024), 2)
        return {
            "ok": True,
            "status": "dry_run",
            "mode": "dry_run",
            "remote_id": f"yt_dry_{vp.stem}",
            "remote_url": "",
            "message": f"[وضع تجريبي] جاهز للنشر على يوتيوب ({privacy}) — الحجم {size_mb} MB — العنوان: {safe_title}",
            "payload": body,
        }

    creds = _load_credentials(settings)
    youtube = build("youtube", "v3", credentials=creds)

    media = MediaFileUpload(
        str(vp),
        mimetype="video/mp4",
        resumable=True,
        chunksize=8 * 1024 * 1024,
    )
    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=media,
    )

    response = None
    while response is None:
        _, response = request.next_chunk()

    video_id = response.get("id", "")
    video_url = f"https://youtube.com/shorts/{video_id}" if video_id else ""

    thumb_note = ""
    if video_id and thumb_path and settings.get("youtube_upload_thumbnail", True) and os.path.exists(thumb_path):
        try:
            youtube.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(thumb_path, mimetype="image/jpeg"),
            ).execute()
            thumb_note = " (مع الصورة المصغرة)"
        except Exception as e:
            thumb_note = f" (تم رفع الفيديو، لكن تعذر رفع الصورة المصغرة: {e})"

    return {
        "ok": True,
        "status": "success",
        "mode": "live",
        "remote_id": video_id,
        "remote_url": video_url,
        "message": f"تم النشر على يوتيوب بنجاح{thumb_note}",
    }
