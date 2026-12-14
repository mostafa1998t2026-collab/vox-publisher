import shutil
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from app import db, drive_sync, vox_reader
from app.publishers import tiktok, youtube

LOCAL_TZ = timezone(timedelta(hours=3))


def now_local() -> datetime:
    """Returns current time in +03:00 (Riyadh/Istanbul) regardless of host OS/container timezone."""
    return datetime.now(LOCAL_TZ).replace(tzinfo=None)


def _load_all_videos(settings: Dict[str, Any], published_map: Optional[Dict[str, Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    if settings.get("storage_mode") == "google_drive":
        return drive_sync.load_drive_videos(settings, published_map)
    vox_path = settings.get("vox_project_path", r"C:\Projects\vox-studio-3")
    return vox_reader.load_vox_videos(vox_path, published_map)


def publish_video_to_platforms(
    video_file: str,
    platforms: List[str],
    title_override: Optional[str] = None,
    yt_desc_override: Optional[str] = None,
    tt_caption_override: Optional[str] = None,
    trigger_source: str = "manual",
    tt_publish_mode: Optional[str] = None,
    tt_privacy_level: Optional[str] = None,
    tt_disable_comment: bool = False,
    tt_disable_duet: bool = False,
    tt_disable_stitch: bool = False,
) -> Dict[str, Any]:
    settings = db.get_settings()
    dry_run = bool(settings.get("dry_run", True))
    vox_path = settings.get("vox_project_path", r"C:\Projects\vox-studio-3")
    is_drive = settings.get("storage_mode") == "google_drive"

    all_videos = _load_all_videos(settings)
    video = next((v for v in all_videos if v["file"] == video_file), None)
    if not video:
        msg = f"الفيديو غير موجود: {video_file}"
        for plat in platforms:
            db.add_publish_log(
                video_file=video_file,
                title=title_override or video_file,
                platform=plat,
                mode="dry_run" if dry_run else "live",
                status="failed",
                message=msg,
                trigger_source=trigger_source,
            )
        return {"ok": False, "error": msg, "results": {}}

    title = (title_override if title_override is not None else video["title"]).strip()
    yt_desc = (yt_desc_override if yt_desc_override is not None else video["publish_youtube"]).strip()
    tt_caption = (tt_caption_override if tt_caption_override is not None else video["publish_tiktok"]).strip()
    tags = vox_reader.extract_hashtags(f"{yt_desc} {video['description']}")

    temp_dir_to_clean: Optional[Path] = None
    video_path = video.get("video_path", "")
    thumb_path = video.get("thumb_path") or None

    if is_drive and not dry_run:
        video_path, thumb_path = drive_sync.download_drive_video_to_temp(video, settings)
        temp_dir_to_clean = Path(video_path).parent

    results: Dict[str, Any] = {}
    all_ok = True

    try:
        for plat in platforms:
            plat = plat.lower().strip()
            try:
                if plat == "youtube":
                    res = youtube.publish_video(
                        video_path=video_path or video["file"],
                        title=title,
                        description=yt_desc,
                        tags=tags,
                        thumb_path=thumb_path,
                        settings=settings,
                        dry_run=dry_run,
                    )
                elif plat == "tiktok":
                    res = tiktok.publish_video(
                        video_path=video_path or video["file"],
                        caption=tt_caption,
                        settings=settings,
                        dry_run=dry_run,
                        publish_mode_override=tt_publish_mode,
                        privacy_level_override=tt_privacy_level,
                        disable_comment=tt_disable_comment,
                        disable_duet=tt_disable_duet,
                        disable_stitch=tt_disable_stitch,
                    )
                else:
                    raise ValueError(f"منصة غير مدعومة: {plat}")

                db.add_publish_log(
                    video_file=video["file"],
                    title=title,
                    platform=plat,
                    mode=res.get("mode", "dry_run" if dry_run else "live"),
                    status=res.get("status", "success"),
                    remote_id=res.get("remote_id", ""),
                    remote_url=res.get("remote_url", ""),
                    message=res.get("message", ""),
                    trigger_source=trigger_source,
                )
                results[plat] = res
            except Exception as e:
                all_ok = False
                err_msg = str(e)
                db.add_publish_log(
                    video_file=video["file"],
                    title=title,
                    platform=plat,
                    mode="dry_run" if dry_run else "live",
                    status="failed",
                    message=err_msg,
                    trigger_source=trigger_source,
                )
                results[plat] = {"ok": False, "status": "failed", "message": err_msg}
    finally:
        if temp_dir_to_clean and temp_dir_to_clean.exists():
            shutil.rmtree(temp_dir_to_clean, ignore_errors=True)

    if all_ok and not dry_run:
        if is_drive:
            try:
                drive_sync.set_drive_video_published(video["file"], True, settings)
            except Exception:
                pass
        else:
            vox_reader.set_vox_video_published(vox_path, video["file"], True)

    return {
        "ok": all_ok,
        "video_file": video["file"],
        "title": title,
        "dry_run": dry_run,
        "results": results,
    }


def publish_oldest_unpublished_video(
    platforms: List[str],
    trigger_source: str = "schedule",
) -> Dict[str, Any]:
    """
    Picks the OLDEST video in Vox Studio 3 (local or Google Drive) that is not marked published
    and has not yet been published to the requested platforms (e.g. 31 -> 32 -> 33 -> 34).
    """
    settings = db.get_settings()
    dry_run = bool(settings.get("dry_run", True))
    published_map = db.get_published_map(include_dry_run=dry_run)

    videos = _load_all_videos(settings, published_map)
    if not videos:
        msg = "لا توجد فيديوهات في مجلد Vox Studio 3 حالياً."
        db.add_publish_log(
            video_file="-",
            title="-",
            platform=",".join(platforms),
            mode="dry_run" if dry_run else "live",
            status="skipped",
            message=msg,
            trigger_source=trigger_source,
        )
        return {"ok": False, "skipped": True, "message": msg}

    # Sort oldest first so it publishes sequentially: 31, then 32, then 33, then 34
    oldest_first = sorted(videos, key=lambda v: v["created"])
    for v in oldest_first:
        if v.get("vox_published"):
            continue
        already = published_map.get(v["file"], {})
        target_platforms = [p for p in platforms if p not in already]
        if target_platforms:
            return publish_video_to_platforms(
                video_file=v["file"],
                platforms=target_platforms,
                trigger_source=trigger_source,
            )

    msg = "جميع الفيديوهات في Vox Studio 3 تم نشرها بالفعل — بانتظار فيديوهات جديدة."
    db.add_publish_log(
        video_file="-",
        title="-",
        platform=",".join(platforms),
        mode="dry_run" if dry_run else "live",
        status="skipped",
        message=msg,
        trigger_source=trigger_source,
    )
    return {"ok": True, "skipped": True, "message": msg}


def publish_latest_video(
    platforms: List[str],
    skip_if_already_published: bool = True,
    trigger_source: str = "schedule",
) -> Dict[str, Any]:
    settings = db.get_settings()
    dry_run = bool(settings.get("dry_run", True))
    vox_path = settings.get("vox_project_path", r"C:\Projects\vox-studio-3")
    published_map = db.get_published_map(include_dry_run=dry_run)

    latest = vox_reader.get_latest_video(vox_path, published_map)
    if not latest:
        msg = "لا توجد فيديوهات في مجلد Vox Studio 3 حالياً."
        db.add_publish_log(
            video_file="-",
            title="-",
            platform=",".join(platforms),
            mode="dry_run" if dry_run else "live",
            status="skipped",
            message=msg,
            trigger_source=trigger_source,
        )
        return {"ok": False, "skipped": True, "message": msg}

    target_platforms = list(platforms)
    if skip_if_already_published:
        if latest.get("vox_published"):
            msg = f"الفيديو الأخير ({latest['file']}) محدد كـ (تم النشر) في Vox Studio 3 — تم التخطي تلقائياً لمنع التكرار."
            db.add_publish_log(
                video_file=latest["file"],
                title=latest["title"],
                platform=",".join(platforms),
                mode="dry_run" if dry_run else "live",
                status="skipped",
                message=msg,
                trigger_source=trigger_source,
            )
            return {"ok": True, "skipped": True, "message": msg, "video_file": latest["file"]}

        already = published_map.get(latest["file"], {})
        target_platforms = [p for p in platforms if p not in already]
        if not target_platforms:
            msg = f"تم نشر آخر فيديو ({latest['file']}) مسبقاً على المنصات المحددة — بانتظار فيديو جديد من Vox Studio 3."
            db.add_publish_log(
                video_file=latest["file"],
                title=latest["title"],
                platform=",".join(platforms),
                mode="dry_run" if dry_run else "live",
                status="skipped",
                message=msg,
                trigger_source=trigger_source,
            )
            return {"ok": True, "skipped": True, "message": msg, "video_file": latest["file"]}

    return publish_video_to_platforms(
        video_file=latest["file"],
        platforms=target_platforms,
        trigger_source=trigger_source,
    )


class PublisherScheduler:
    def __init__(self, poll_seconds: int = 15):
        self.poll_seconds = poll_seconds
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.last_tick: str = ""
        self._last_drive_sync_ts: float = 0.0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="VoxPublisherScheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=3)

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.tick()
            except Exception as e:
                print(f"[Scheduler Error] {e}")
            self._stop_event.wait(self.poll_seconds)

    def tick(self) -> None:
        now = now_local()
        self.last_tick = now.isoformat(timespec="seconds")

        # 0. Auto-sync new unpublished local videos to Google Drive every 2 minutes
        settings = db.get_settings()
        if (
            settings.get("auto_drive_sync", True)
            and settings.get("storage_mode", "local") == "local"
            and db.get_oauth_token("google_drive") is not None
            and (time.time() - self._last_drive_sync_ts) >= 120
        ):
            self._last_drive_sync_ts = time.time()
            try:
                res = drive_sync.sync_local_to_drive(settings["vox_project_path"], settings)
                if res.get("uploaded_count", 0) > 0:
                    db.add_publish_log(
                        video_file=", ".join(res.get("uploaded_files", [])),
                        title=f"مزامنة تلقائية ({res['uploaded_count']} فيديو)",
                        platform="google_drive",
                        mode="auto",
                        status="success",
                        message=f"تم رفع {res['uploaded_count']} فيديو جديد تلقائياً إلى Google Drive",
                        trigger_source="auto_drive_sync",
                    )
            except Exception as e:
                print(f"[Auto Drive Sync Error] {e}")

        # 1. Check one-time scheduled jobs
        pending_jobs = db.list_scheduled_jobs(status="pending")
        for job in pending_jobs:
            try:
                sched_dt = datetime.fromisoformat(job["scheduled_at"])
            except Exception:
                continue
            if now >= sched_dt:
                db.update_scheduled_job(job["id"], "running", {})
                res = publish_video_to_platforms(
                    video_file=job["video_file"],
                    platforms=job["platforms"],
                    title_override=job["title"],
                    yt_desc_override=job["youtube_description"],
                    tt_caption_override=job["tiktok_caption"],
                    trigger_source=f"scheduled_job#{job['id']}",
                )
                final_status = "done" if res.get("ok") else "failed"
                db.update_scheduled_job(job["id"], final_status, res)

        # 2. Check recurring schedules
        today_str = now.strftime("%Y-%m-%d")
        weekday = now.weekday()  # Monday=0 .. Sunday=6
        now_mins = now.hour * 60 + now.minute

        for sched in db.list_recurring_schedules():
            if not sched["enabled"]:
                continue
            if sched["last_triggered_date"] == today_str:
                continue
            if weekday not in sched["days"]:
                continue
            try:
                hh, mm = map(int, sched["time_hhmm"].split(":"))
                target_mins = hh * 60 + mm
            except Exception:
                continue

            # Trigger within a 2-hour window after scheduled time (handles brief cold-starts/restarts)
            diff = now_mins - target_mins
            if 0 <= diff <= 120:
                db.update_recurring_schedule(sched["id"], {"last_triggered_date": today_str})
                if sched["mode"] == "oldest_unpublished":
                    publish_oldest_unpublished_video(
                        platforms=sched["platforms"],
                        trigger_source=f"recurring#{sched['id']}:{sched['name']}",
                    )
                else:
                    publish_latest_video(
                        platforms=sched["platforms"],
                        skip_if_already_published=(sched["mode"] == "latest_unpublished"),
                        trigger_source=f"recurring#{sched['id']}:{sched['name']}",
                    )

    def get_next_run_info(self) -> Optional[Dict[str, Any]]:
        now = now_local()
        candidates = []

        # One-time pending jobs
        for job in db.list_scheduled_jobs(status="pending"):
            try:
                dt = datetime.fromisoformat(job["scheduled_at"])
                if dt >= now:
                    candidates.append(
                        {
                            "at": dt,
                            "type": "one_time",
                            "label": f"فيديو مجدول: {job['title']}",
                            "platforms": job["platforms"],
                        }
                    )
            except Exception:
                pass

        # Recurring schedules (look ahead 7 days)
        for sched in db.list_recurring_schedules():
            if not sched["enabled"] or not sched["days"]:
                continue
            try:
                hh, mm = map(int, sched["time_hhmm"].split(":"))
            except Exception:
                continue
            for offset in range(0, 8):
                day_dt = (now + timedelta(days=offset)).replace(hour=hh, minute=mm, second=0, microsecond=0)
                if day_dt.weekday() not in sched["days"]:
                    continue
                if offset == 0 and sched["last_triggered_date"] == now.strftime("%Y-%m-%d"):
                    continue
                if day_dt > now:
                    candidates.append(
                        {
                            "at": day_dt,
                            "type": "recurring",
                            "label": sched["name"],
                            "platforms": sched["platforms"],
                        }
                    )
                    break

        if not candidates:
            return None
        candidates.sort(key=lambda x: x["at"])
        nxt = candidates[0]
        return {
            "scheduled_at": nxt["at"].strftime("%Y-%m-%d %H:%M"),
            "type": nxt["type"],
            "label": nxt["label"],
            "platforms": nxt["platforms"],
        }


scheduler_instance = PublisherScheduler(poll_seconds=15)
