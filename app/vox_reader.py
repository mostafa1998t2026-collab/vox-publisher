import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


def extract_hashtags(text: str) -> List[str]:
    if not text:
        return []
    tags = re.findall(r"#([^\s#]+)", text)
    # Deduplicate preserving order
    seen = set()
    result = []
    for t in tags:
        clean = t.strip(".,!؟?،:;()[]{}\"'")
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            result.append(clean)
    return result[:30]


def inspect_vox_project(project_path: str) -> Dict[str, Any]:
    root = Path(project_path)
    data_dir = root / "data"
    out_dir = root / "out"
    ui_videos_path = data_dir / "ui_videos.json"

    exists = root.exists() and root.is_dir()
    has_ui_videos = ui_videos_path.exists()
    has_out_dir = out_dir.exists()

    mp4_count = len(list(out_dir.glob("*.mp4"))) if has_out_dir else 0

    return {
        "project_path": str(root),
        "exists": exists,
        "has_ui_videos": has_ui_videos,
        "has_out_dir": has_out_dir,
        "mp4_count": mp4_count,
        "ok": exists and has_out_dir,
    }


def load_vox_videos(project_path: str, published_map: Optional[Dict[str, Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """
    Reads videos from Vox Studio 3 (data/ui_videos.json + out/*.mp4).
    Sorted newest first.
    """
    published_map = published_map or {}
    root = Path(project_path)
    out_dir = root / "out"
    ui_videos_path = root / "data" / "ui_videos.json"

    raw_entries: List[Dict[str, Any]] = []
    if ui_videos_path.exists():
        try:
            with open(ui_videos_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    raw_entries = data
        except Exception:
            raw_entries = []

    indexed_files = set()
    videos: List[Dict[str, Any]] = []

    for item in raw_entries:
        filename = item.get("file", "")
        if not filename:
            continue
        video_path = out_dir / filename
        if not video_path.exists():
            continue
        indexed_files.add(filename)

        thumb_name = video_path.stem + "_thumb.jpg"
        thumb_path = out_dir / thumb_name
        stat = video_path.stat()
        created_ts = item.get("created") or int(stat.st_mtime)

        title = (item.get("title") or video_path.stem).strip()
        description = (item.get("description") or "").strip()
        publish_youtube = (item.get("publish_youtube") or description or title).strip()
        publish_tiktok = (item.get("publish_tiktok") or f"{title}\n{description}".strip()).strip()

        pub_status = published_map.get(filename, {})
        videos.append(
            {
                "file": filename,
                "video_path": str(video_path),
                "thumb_file": thumb_name if thumb_path.exists() else "",
                "thumb_path": str(thumb_path) if thumb_path.exists() else "",
                "size_bytes": stat.st_size,
                "size_mb": round(stat.st_size / (1024 * 1024), 2),
                "created": created_ts,
                "created_str": datetime.fromtimestamp(created_ts).strftime("%Y-%m-%d %H:%M"),
                "title": title,
                "description": description,
                "publish_youtube": publish_youtube,
                "publish_tiktok": publish_tiktok,
                "hashtags": extract_hashtags(f"{description} {publish_youtube} {publish_tiktok}"),
                "vox_published": bool(item.get("published", False)),
                "published": {
                    "youtube": pub_status.get("youtube"),
                    "tiktok": pub_status.get("tiktok"),
                },
            }
        )

    # Also include any .mp4 files in out/ that weren't in ui_videos.json
    if out_dir.exists():
        for mp4 in out_dir.glob("*.mp4"):
            if mp4.name in indexed_files:
                continue
            stat = mp4.stat()
            created_ts = int(stat.st_mtime)
            thumb_name = mp4.stem + "_thumb.jpg"
            thumb_path = out_dir / thumb_name
            pub_status = published_map.get(mp4.name, {})
            videos.append(
                {
                    "file": mp4.name,
                    "video_path": str(mp4),
                    "thumb_file": thumb_name if thumb_path.exists() else "",
                    "thumb_path": str(thumb_path) if thumb_path.exists() else "",
                    "size_bytes": stat.st_size,
                    "size_mb": round(stat.st_size / (1024 * 1024), 2),
                    "created": created_ts,
                    "created_str": datetime.fromtimestamp(created_ts).strftime("%Y-%m-%d %H:%M"),
                    "title": mp4.stem,
                    "description": "",
                    "publish_youtube": mp4.stem,
                    "publish_tiktok": mp4.stem,
                    "hashtags": [],
                    "vox_published": False,
                    "published": {
                        "youtube": pub_status.get("youtube"),
                        "tiktok": pub_status.get("tiktok"),
                    },
                }
            )

    videos.sort(key=lambda x: x["created"], reverse=True)
    return videos


def get_latest_video(project_path: str, published_map: Optional[Dict[str, Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    videos = load_vox_videos(project_path, published_map)
    return videos[0] if videos else None


def find_video_by_file(project_path: str, filename: str, published_map: Optional[Dict[str, Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    for v in load_vox_videos(project_path, published_map):
        if v["file"] == filename:
            return v
    return None


def set_vox_video_published(project_path: str, filename: str, published: bool) -> bool:
    """Updates the 'published' flag for a video in Vox Studio 3's data/ui_videos.json."""
    ui_videos_path = Path(project_path) / "data" / "ui_videos.json"
    if not ui_videos_path.exists():
        return False
    try:
        with open(ui_videos_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            return False
        updated = False
        for item in data:
            if item.get("file") == filename:
                item["published"] = bool(published)
                updated = True
                break
        if updated:
            with open(ui_videos_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        return updated
    except Exception:
        return False
