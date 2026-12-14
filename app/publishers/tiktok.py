import base64
import hashlib
import math
import secrets
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Optional

import requests

from app import db

TIKTOK_AUTH_URI = "https://www.tiktok.com/v2/auth/authorize/"
TIKTOK_TOKEN_URI = "https://open.tiktokapis.com/v2/oauth/token/"
TIKTOK_USER_INFO_URI = "https://open.tiktokapis.com/v2/user/info/"
TIKTOK_CREATOR_INFO_URI = "https://open.tiktokapis.com/v2/post/publish/creator_info/query/"
TIKTOK_INBOX_INIT_URI = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
TIKTOK_DIRECT_INIT_URI = "https://open.tiktokapis.com/v2/post/publish/video/init/"
TIKTOK_STATUS_URI = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"

# state -> {code_verifier, redirect_uri}
_PENDING_PKCE: Dict[str, Dict[str, str]] = {}


def _generate_pkce():
    # TikTok Desktop Login Kit requires hex-encoded SHA-256 for code_challenge
    verifier = secrets.token_urlsafe(48)[:64]
    challenge = hashlib.sha256(verifier.encode("ascii")).hexdigest()
    return verifier, challenge


def get_auth_url(settings: Dict[str, Any], redirect_uri: str) -> str:
    client_key = (settings.get("tiktok_client_key") or "").strip()
    if not client_key:
        raise ValueError("يرجى إدخال TikTok Client Key في الإعدادات أولاً.")

    effective_redirect = (settings.get("tiktok_redirect_uri") or "").strip() or redirect_uri
    state = secrets.token_urlsafe(24)
    _PENDING_PKCE[state] = {
        "redirect_uri": effective_redirect,
    }

    mode = settings.get("tiktok_publish_mode", "inbox")
    scopes = "user.info.basic,video.upload"
    if mode == "direct":
        scopes = "user.info.basic,video.upload,video.publish"

    params = {
        "client_key": client_key,
        "scope": scopes,
        "response_type": "code",
        "redirect_uri": effective_redirect,
        "state": state,
    }
    return f"{TIKTOK_AUTH_URI}?{urllib.parse.urlencode(params)}"


def exchange_code(settings: Dict[str, Any], code: str, state: str, fallback_redirect_uri: str) -> Dict[str, Any]:
    client_key = (settings.get("tiktok_client_key") or "").strip()
    client_secret = (settings.get("tiktok_client_secret") or "").strip()
    if not client_key or not client_secret:
        raise ValueError("TikTok Client Key أو Client Secret غير مضبوط.")

    pkce = _PENDING_PKCE.pop(state, {})
    redirect_uri = pkce.get("redirect_uri", fallback_redirect_uri)
    code_verifier = pkce.get("code_verifier", "")

    payload = {
        "client_key": client_key,
        "client_secret": client_secret,
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": redirect_uri,
    }
    if code_verifier:
        payload["code_verifier"] = code_verifier

    resp = requests.post(
        TIKTOK_TOKEN_URI,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data=payload,
        timeout=30,
    )
    data = resp.json()
    if resp.status_code != 200 or "access_token" not in data:
        raise RuntimeError(f"فشل ربط تيك توك: {data.get('error_description') or data}")

    now = int(time.time())
    token_data = {
        "access_token": data["access_token"],
        "refresh_token": data.get("refresh_token", ""),
        "expires_at": now + int(data.get("expires_in", 86400)) - 120,
        "refresh_expires_at": now + int(data.get("refresh_expires_in", 31536000)),
        "open_id": data.get("open_id", ""),
        "scope": data.get("scope", ""),
    }

    account_name = "TikTok Account"
    try:
        u_resp = requests.get(
            TIKTOK_USER_INFO_URI,
            headers={"Authorization": f"Bearer {token_data['access_token']}"},
            params={"fields": "open_id,display_name,username"},
            timeout=20,
        )
        u_data = u_resp.json().get("data", {}).get("user", {})
        account_name = u_data.get("display_name") or u_data.get("username") or account_name
    except Exception:
        pass

    db.save_oauth_token("tiktok", token_data, account_name=account_name)
    return {"connected": True, "account_name": account_name}


def _get_valid_access_token(settings: Dict[str, Any]) -> str:
    saved = db.get_oauth_token("tiktok")
    if not saved:
        raise RuntimeError("حساب تيك توك غير مربوط. اذهب إلى الإعدادات واضغط (ربط حساب تيك توك).")

    token_data = dict(saved["token"])
    now = int(time.time())
    if now < int(token_data.get("expires_at", 0)):
        return token_data["access_token"]

    # Refresh token
    client_key = (settings.get("tiktok_client_key") or "").strip()
    client_secret = (settings.get("tiktok_client_secret") or "").strip()
    refresh_token = token_data.get("refresh_token", "")
    if not refresh_token:
        raise RuntimeError("انتهت صلاحية جلسة تيك توك. يرجى إعادة ربط الحساب من الإعدادات.")

    resp = requests.post(
        TIKTOK_TOKEN_URI,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data={
            "client_key": client_key,
            "client_secret": client_secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        },
        timeout=30,
    )
    data = resp.json()
    if resp.status_code != 200 or "access_token" not in data:
        raise RuntimeError(f"فشل تجديد توكن تيك توك: {data}")

    token_data["access_token"] = data["access_token"]
    if data.get("refresh_token"):
        token_data["refresh_token"] = data["refresh_token"]
    token_data["expires_at"] = now + int(data.get("expires_in", 86400)) - 120
    db.save_oauth_token("tiktok", token_data, account_name=saved.get("account_name", ""))
    return token_data["access_token"]


def query_creator_info(settings: Dict[str, Any]) -> Dict[str, Any]:
    """
    Calls TikTok Creator Info API (/v2/post/publish/creator_info/query/)
    to fetch creator nickname, avatar, allowed privacy levels, and interaction limits.
    """
    access_token = _get_valid_access_token(settings)
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json; charset=UTF-8",
    }
    resp = requests.post(TIKTOK_CREATOR_INFO_URI, headers=headers, json={}, timeout=20)
    data = resp.json()
    err = data.get("error", {})
    if resp.status_code != 200 or err.get("code", "ok") != "ok":
        raise RuntimeError(f"فشل جلب معلومات منشئ تيك توك (Creator Info): {err.get('message') or data}")
    return data.get("data", {})


def publish_video(
    video_path: str,
    caption: str,
    settings: Dict[str, Any],
    dry_run: bool = False,
    publish_mode_override: Optional[str] = None,
    privacy_level_override: Optional[str] = None,
    disable_comment: bool = False,
    disable_duet: bool = False,
    disable_stitch: bool = False,
) -> Dict[str, Any]:
    vp = Path(video_path)
    if not vp.exists():
        raise FileNotFoundError(f"ملف الفيديو غير موجود: {video_path}")

    video_size = vp.stat().st_size
    size_mb = round(video_size / (1024 * 1024), 2)
    safe_caption = (caption or vp.stem).strip()[:2200]
    mode = (publish_mode_override or settings.get("tiktok_publish_mode", "inbox")).strip()
    privacy = (privacy_level_override or settings.get("tiktok_privacy_level", "PUBLIC_TO_EVERYONE")).strip()

    # TikTok chunk rules:
    # - Single chunk allowed for <= 64MB (chunk_size = video_size, total_chunk_count = 1)
    # - For larger videos, use 10MB chunks
    if video_size <= 64 * 1024 * 1024:
        chunk_size = video_size
        total_chunks = 1
    else:
        chunk_size = 10 * 1024 * 1024
        total_chunks = math.floor(video_size / chunk_size)

    source_info = {
        "source": "FILE_UPLOAD",
        "video_size": video_size,
        "chunk_size": chunk_size,
        "total_chunk_count": total_chunks,
    }

    if mode == "direct":
        init_url = TIKTOK_DIRECT_INIT_URI
        init_body = {
            "post_info": {
                "title": safe_caption,
                "privacy_level": privacy,
                "disable_duet": bool(disable_duet),
                "disable_comment": bool(disable_comment),
                "disable_stitch": bool(disable_stitch),
            },
            "source_info": source_info,
        }
    else:
        init_url = TIKTOK_INBOX_INIT_URI
        init_body = {
            "source_info": source_info,
        }

    if dry_run:
        mode_ar = "نشر مباشر (Direct)" if mode == "direct" else "مسودة في صندوق تيك توك (Inbox Draft)"
        return {
            "ok": True,
            "status": "dry_run",
            "mode": "dry_run",
            "remote_id": f"tt_dry_{vp.stem}",
            "remote_url": "",
            "message": f"[وضع تجريبي] جاهز للرفع على تيك توك ({mode_ar}) — الحجم {size_mb} MB — الوصف: {safe_caption[:80]}",
            "payload": init_body,
        }

    access_token = _get_valid_access_token(settings)
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json; charset=UTF-8",
    }

    init_resp = requests.post(init_url, headers=headers, json=init_body, timeout=30)
    init_json = init_resp.json()
    err = init_json.get("error", {})
    if init_resp.status_code != 200 or err.get("code", "ok") != "ok":
        raise RuntimeError(f"فشل تهيئة رفع تيك توك: {err.get('message') or init_json}")

    data = init_json.get("data", {})
    upload_url = data.get("upload_url")
    publish_id = data.get("publish_id", "")
    if not upload_url:
        raise RuntimeError(f"لم يُرجع تيك توك رابط الرفع: {init_json}")

    # Upload chunks via PUT
    with open(vp, "rb") as f:
        for idx in range(total_chunks):
            start = idx * chunk_size
            # Last chunk absorbs any trailing bytes per TikTok spec
            if idx == total_chunks - 1:
                chunk_data = f.read()
            else:
                chunk_data = f.read(chunk_size)
            end = start + len(chunk_data) - 1
            put_headers = {
                "Content-Type": "video/mp4",
                "Content-Length": str(len(chunk_data)),
                "Content-Range": f"bytes {start}-{end}/{video_size}",
            }
            put_resp = requests.put(upload_url, headers=put_headers, data=chunk_data, timeout=300)
            if put_resp.status_code not in (200, 201, 206):
                raise RuntimeError(f"فشل رفع جزء الفيديو لتيك توك (HTTP {put_resp.status_code}): {put_resp.text}")

    mode_msg = (
        "تم النشر المباشر على تيك توك بنجاح!"
        if mode == "direct"
        else "تم رفع الفيديو إلى صندوق المسودات في تطبيق تيك توك (Inbox Draft) بنجاح! افتح تطبيق تيك توك للمراجعة والنشر."
    )
    return {
        "ok": True,
        "status": "success",
        "mode": mode,
        "remote_id": publish_id,
        "remote_url": "",
        "message": mode_msg,
    }
