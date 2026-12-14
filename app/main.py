import html
import urllib.parse
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel

from app import db, drive_sync, vox_reader
from app.publishers import tiktok, youtube
from app.scheduler import publish_latest_video, publish_video_to_platforms, scheduler_instance

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = BASE_DIR / "web"


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    scheduler_instance.start()
    yield
    scheduler_instance.stop()


app = FastAPI(title="Vox Publisher — Auto Scheduler for YouTube & TikTok", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# --- Pydantic Models ---

class SettingsUpdate(BaseModel):
    vox_project_path: Optional[str] = None
    storage_mode: Optional[str] = None
    drive_folder_name: Optional[str] = None
    auto_drive_sync: Optional[bool] = None
    dry_run: Optional[bool] = None
    youtube_client_id: Optional[str] = None
    youtube_client_secret: Optional[str] = None
    youtube_privacy: Optional[str] = None
    youtube_category_id: Optional[str] = None
    youtube_upload_thumbnail: Optional[bool] = None
    tiktok_client_key: Optional[str] = None
    tiktok_client_secret: Optional[str] = None
    tiktok_redirect_uri: Optional[str] = None
    tiktok_publish_mode: Optional[str] = None
    tiktok_privacy_level: Optional[str] = None
    base_url: Optional[str] = None


class PublishNowRequest(BaseModel):
    video_file: str
    platforms: List[str] = ["youtube", "tiktok"]
    title: Optional[str] = None
    youtube_description: Optional[str] = None
    tiktok_caption: Optional[str] = None
    tiktok_publish_mode: Optional[str] = None
    tiktok_privacy_level: Optional[str] = None
    tiktok_disable_comment: bool = False
    tiktok_disable_duet: bool = False
    tiktok_disable_stitch: bool = False


class PublishLatestRequest(BaseModel):
    platforms: List[str] = ["youtube", "tiktok"]
    skip_if_already_published: bool = False


class TogglePublishedRequest(BaseModel):
    video_file: str
    published: bool


class RecurringScheduleCreate(BaseModel):
    name: str
    time_hhmm: str
    days: List[int]
    platforms: List[str]
    mode: str = "oldest_unpublished"
    enabled: bool = True


class RecurringScheduleUpdate(BaseModel):
    name: Optional[str] = None
    time_hhmm: Optional[str] = None
    days: Optional[List[int]] = None
    platforms: Optional[List[str]] = None
    mode: Optional[str] = None
    enabled: Optional[bool] = None


class ScheduledJobCreate(BaseModel):
    video_file: str
    title: str
    youtube_description: str
    tiktok_caption: str
    platforms: List[str]
    scheduled_at: str  # ISO format YYYY-MM-DDTHH:MM


# --- Web UI ---

@app.get("/", response_class=HTMLResponse)
def index():
    index_file = WEB_DIR / "index.html"
    if not index_file.exists():
        return HTMLResponse("<h1>Vox Publisher UI not found</h1>", status_code=404)
    return HTMLResponse(index_file.read_text(encoding="utf-8"))


@app.get("/privacy", response_class=HTMLResponse)
def privacy_policy():
    page = WEB_DIR / "privacy.html"
    if not page.exists():
        return HTMLResponse("<h1>Privacy Policy not found</h1>", status_code=404)
    return HTMLResponse(page.read_text(encoding="utf-8"))


@app.get("/terms", response_class=HTMLResponse)
def terms_of_service():
    page = WEB_DIR / "terms.html"
    if not page.exists():
        return HTMLResponse("<h1>Terms of Service not found</h1>", status_code=404)
    return HTMLResponse(page.read_text(encoding="utf-8"))


@app.get("/health")
def health():
    return {"ok": True, "scheduler_last_tick": scheduler_instance.last_tick}


# --- Status & Overview ---

@app.get("/api/status")
def api_status():
    settings = db.get_settings()
    storage_mode = settings.get("storage_mode", "local")
    yt_tok = db.get_oauth_token("youtube")
    tt_tok = db.get_oauth_token("tiktok")
    drive_tok = db.get_oauth_token("google_drive")
    pub_map = db.get_published_map(include_dry_run=False)

    if storage_mode == "google_drive":
        try:
            all_videos = drive_sync.load_drive_videos(settings, pub_map)
            vox_info = {
                "project_path": f"Google Drive / {settings.get('drive_folder_name', 'Vox Studio 3')}",
                "exists": True,
                "has_ui_videos": True,
                "has_out_dir": True,
                "mp4_count": len(all_videos),
                "ok": True,
            }
        except Exception as e:
            all_videos = []
            vox_info = {
                "project_path": f"Google Drive (خطأ: {e})",
                "exists": False,
                "has_ui_videos": False,
                "has_out_dir": False,
                "mp4_count": 0,
                "ok": False,
            }
    else:
        vox_info = vox_reader.inspect_vox_project(settings["vox_project_path"])
        all_videos = vox_reader.load_vox_videos(settings["vox_project_path"], pub_map) if vox_info["ok"] else []

    latest = all_videos[0] if all_videos else None

    # Find the next video that will be auto-published (oldest unpublished)
    next_auto_video = None
    for v in sorted(all_videos, key=lambda x: x["created"]):
        if not v.get("vox_published"):
            already = pub_map.get(v["file"], {})
            if "youtube" not in already or "tiktok" not in already:
                next_auto_video = v
                break

    return {
        "vox": vox_info,
        "dry_run": bool(settings.get("dry_run", True)),
        "youtube": {
            "configured": bool(settings.get("youtube_client_id") and settings.get("youtube_client_secret")),
            "connected": yt_tok is not None,
            "account_name": yt_tok["account_name"] if yt_tok else "",
        },
        "tiktok": {
            "configured": bool(settings.get("tiktok_client_key") and settings.get("tiktok_client_secret")),
            "connected": tt_tok is not None,
            "account_name": tt_tok["account_name"] if tt_tok else "",
            "publish_mode": settings.get("tiktok_publish_mode", "inbox"),
        },
        "google_drive": {
            "connected": drive_tok is not None,
            "account_name": drive_tok["account_name"] if drive_tok else "",
        },
        "latest_video": latest,
        "next_auto_video": next_auto_video,
        "next_run": scheduler_instance.get_next_run_info(),
        "scheduler_last_tick": scheduler_instance.last_tick,
    }


# --- Vox Videos & Media ---

@app.get("/api/videos")
def api_videos():
    settings = db.get_settings()
    pub_map = db.get_published_map(include_dry_run=False)
    if settings.get("storage_mode") == "google_drive":
        videos = drive_sync.load_drive_videos(settings, pub_map)
    else:
        videos = vox_reader.load_vox_videos(settings["vox_project_path"], pub_map)
    return {"videos": videos, "count": len(videos)}


@app.post("/api/drive/sync")
def api_drive_sync():
    settings = db.get_settings()
    try:
        return drive_sync.sync_local_to_drive(settings["vox_project_path"], settings)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/videos/published")
def api_toggle_video_published(req: TogglePublishedRequest):
    settings = db.get_settings()
    if settings.get("storage_mode") == "google_drive":
        ok = drive_sync.set_drive_video_published(req.video_file, req.published, settings)
    else:
        ok = vox_reader.set_vox_video_published(settings["vox_project_path"], req.video_file, req.published)
    return {"ok": ok, "video_file": req.video_file, "published": req.published}


@app.get("/api/media/{filename}")
def api_media(filename: str):
    # Prevent path traversal
    safe_name = Path(filename).name
    settings = db.get_settings()
    if settings.get("storage_mode") == "google_drive":
        try:
            cached = drive_sync.get_or_cache_drive_media(safe_name, settings)
            if cached and cached.exists():
                return FileResponse(str(cached))
        except Exception:
            pass
        raise HTTPException(status_code=404, detail="Drive media file not found")

    media_path = Path(settings["vox_project_path"]) / "out" / safe_name
    if not media_path.exists() or not media_path.is_file():
        raise HTTPException(status_code=404, detail="Media file not found")
    return FileResponse(str(media_path))


# --- TikTok Creator Info ---

@app.get("/api/tiktok/creator-info")
def api_tiktok_creator_info():
    settings = db.get_settings()
    try:
        info = tiktok.query_creator_info(settings)
        return {"ok": True, "creator_info": info}
    except Exception as e:
        return {"ok": False, "creator_info": None, "error": str(e)}


# --- Publishing ---

@app.post("/api/publish/now")
def api_publish_now(req: PublishNowRequest):
    if not req.platforms:
        raise HTTPException(status_code=400, detail="اختر منصة واحدة على الأقل (يوتيوب أو تيك توك).")
    return publish_video_to_platforms(
        video_file=req.video_file,
        platforms=req.platforms,
        title_override=req.title,
        yt_desc_override=req.youtube_description,
        tt_caption_override=req.tiktok_caption,
        trigger_source="manual",
        tt_publish_mode=req.tiktok_publish_mode,
        tt_privacy_level=req.tiktok_privacy_level,
        tt_disable_comment=req.tiktok_disable_comment,
        tt_disable_duet=req.tiktok_disable_duet,
        tt_disable_stitch=req.tiktok_disable_stitch,
    )


@app.post("/api/publish/latest")
def api_publish_latest(req: PublishLatestRequest):
    if not req.platforms:
        raise HTTPException(status_code=400, detail="اختر منصة واحدة على الأقل.")
    return publish_latest_video(
        platforms=req.platforms,
        skip_if_already_published=req.skip_if_already_published,
        trigger_source="manual_latest",
    )


# --- Recurring Schedules ---

@app.get("/api/schedules")
def api_list_schedules():
    return {"schedules": db.list_recurring_schedules()}


@app.post("/api/schedules")
def api_create_schedule(req: RecurringScheduleCreate):
    return db.create_recurring_schedule(
        name=req.name,
        time_hhmm=req.time_hhmm,
        days=req.days,
        platforms=req.platforms,
        mode=req.mode,
        enabled=req.enabled,
    )


@app.patch("/api/schedules/{schedule_id}")
def api_update_schedule(schedule_id: int, req: RecurringScheduleUpdate):
    fields = {k: v for k, v in req.model_dump().items() if v is not None}
    updated = db.update_recurring_schedule(schedule_id, fields)
    if not updated:
        raise HTTPException(status_code=404, detail="الجدول غير موجود")
    return updated


@app.delete("/api/schedules/{schedule_id}")
def api_delete_schedule(schedule_id: int):
    if not db.delete_recurring_schedule(schedule_id):
        raise HTTPException(status_code=404, detail="الجدول غير موجود")
    return {"ok": True}


# --- One-time Scheduled Jobs ---

@app.get("/api/jobs")
def api_list_jobs():
    return {"jobs": db.list_scheduled_jobs()}


@app.post("/api/jobs")
def api_create_job(req: ScheduledJobCreate):
    return db.create_scheduled_job(
        video_file=req.video_file,
        title=req.title,
        youtube_description=req.youtube_description,
        tiktok_caption=req.tiktok_caption,
        platforms=req.platforms,
        scheduled_at=req.scheduled_at,
    )


@app.delete("/api/jobs/{job_id}")
def api_delete_job(job_id: int):
    if not db.delete_scheduled_job(job_id):
        raise HTTPException(status_code=404, detail="المهمة غير موجودة")
    return {"ok": True}


# --- Logs ---

@app.get("/api/logs")
def api_logs(limit: int = Query(100, ge=1, le=500)):
    return {"logs": db.list_publish_logs(limit=limit)}


# --- Settings ---

@app.get("/api/settings")
def api_get_settings():
    return db.get_settings()


@app.post("/api/settings")
def api_update_settings(req: SettingsUpdate):
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    return db.update_settings(updates)


# --- OAuth: YouTube ---

@app.get("/auth/youtube/start")
def auth_youtube_start(request: Request):
    settings = db.get_settings()
    base = (settings.get("base_url") or str(request.base_url)).rstrip("/")
    redirect_uri = f"{base}/auth/youtube/callback"
    try:
        url = youtube.get_auth_url(settings, redirect_uri)
        return RedirectResponse(url)
    except Exception as e:
        return HTMLResponse(f"<h2 dir='rtl'>خطأ: {html.escape(str(e))}</h2><p dir='rtl'><a href='/'>عودة للوحة التحكم</a></p>", status_code=400)


@app.get("/auth/youtube/callback")
def auth_youtube_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    if error:
        return HTMLResponse(f"<h2 dir='rtl'>تم إلغاء الربط: {html.escape(error)}</h2><a href='/'>عودة</a>", status_code=400)
    settings = db.get_settings()
    base = (settings.get("base_url") or str(request.base_url)).rstrip("/")
    redirect_uri = f"{base}/auth/youtube/callback"
    try:
        if state.startswith("drive_"):
            drive_sync.exchange_code(settings, code, state, redirect_uri)
            return RedirectResponse("/?connected=google_drive")
        youtube.exchange_code(settings, code, state, redirect_uri)
        return RedirectResponse("/?connected=youtube")
    except Exception as e:
        return HTMLResponse(f"<h2 dir='rtl'>فشل الربط: {html.escape(str(e))}</h2><p dir='rtl'><a href='/'>عودة للوحة التحكم</a></p>", status_code=400)


@app.get("/auth/drive/start")
def auth_drive_start(request: Request):
    settings = db.get_settings()
    base = (settings.get("base_url") or str(request.base_url)).rstrip("/")
    # Reuse the already-registered Google OAuth redirect URI
    redirect_uri = f"{base}/auth/youtube/callback"
    try:
        url = drive_sync.get_auth_url(settings, redirect_uri)
        return RedirectResponse(url)
    except Exception as e:
        return HTMLResponse(f"<h2 dir='rtl'>خطأ: {html.escape(str(e))}</h2><p dir='rtl'><a href='/'>عودة للوحة التحكم</a></p>", status_code=400)


@app.post("/auth/drive/disconnect")
def auth_drive_disconnect():
    db.delete_oauth_token("google_drive")
    return {"ok": True}


@app.post("/auth/youtube/disconnect")
def auth_youtube_disconnect():
    db.delete_oauth_token("youtube")
    return {"ok": True}


# --- OAuth: TikTok ---

@app.get("/auth/tiktok/start")
def auth_tiktok_start(request: Request):
    settings = db.get_settings()
    base = (settings.get("base_url") or str(request.base_url)).rstrip("/")
    redirect_uri = f"{base}/auth/tiktok/callback"
    try:
        url = tiktok.get_auth_url(settings, redirect_uri)
        return RedirectResponse(url)
    except Exception as e:
        return HTMLResponse(f"<h2 dir='rtl'>خطأ: {html.escape(str(e))}</h2><p dir='rtl'><a href='/'>عودة للوحة التحكم</a></p>", status_code=400)


@app.get("/auth/tiktok/callback")
def auth_tiktok_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    if error:
        return HTMLResponse(f"<h2 dir='rtl'>تم إلغاء ربط تيك توك: {html.escape(error)}</h2><a href='/'>عودة</a>", status_code=400)
    settings = db.get_settings()
    base = (settings.get("base_url") or str(request.base_url)).rstrip("/")
    redirect_uri = f"{base}/auth/tiktok/callback"
    try:
        tiktok.exchange_code(settings, code, state, redirect_uri)
        return RedirectResponse("/?connected=tiktok")
    except Exception as e:
        return HTMLResponse(f"<h2 dir='rtl'>فشل ربط تيك توك: {html.escape(str(e))}</h2><p dir='rtl'><a href='/'>عودة للوحة التحكم</a></p>", status_code=400)


class TikTokCompleteRequest(BaseModel):
    callback_url: str


@app.post("/auth/tiktok/complete")
def auth_tiktok_complete(req: TikTokCompleteRequest):
    raw = (req.callback_url or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="الصق الرابط الذي ظهر في المتصفح بعد الموافقة.")
    parsed = urllib.parse.urlparse(raw)
    qs = urllib.parse.parse_qs(parsed.query)
    code = (qs.get("code") or [""])[0]
    state = (qs.get("state") or [""])[0]
    if not code and "://" not in raw:
        # User pasted the code directly
        code = raw
    if not code:
        raise HTTPException(status_code=400, detail="لم يتم العثور على رمز code داخل الرابط.")
    settings = db.get_settings()
    redirect_uri = (settings.get("tiktok_redirect_uri") or "https://example.com/callback").strip()
    try:
        res = tiktok.exchange_code(settings, code, state, redirect_uri)
        return {"ok": True, **res}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/auth/tiktok/disconnect")
def auth_tiktok_disconnect():
    db.delete_oauth_token("tiktok")
    return {"ok": True}
