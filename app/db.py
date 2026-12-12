import base64
import json
import os
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "publisher.db"

_LOCK = threading.RLock()

DEFAULT_SETTINGS: Dict[str, Any] = {
    "vox_project_path": r"C:\Projects\vox-studio-3",
    "storage_mode": "local",  # "local" or "google_drive"
    "drive_folder_name": "Vox Studio 3",
    "auto_drive_sync": True,
    "dry_run": True,
    "youtube_client_id": "",
    "youtube_client_secret": "",
    "youtube_privacy": "public",
    "youtube_category_id": "27",
    "youtube_upload_thumbnail": True,
    "tiktok_client_key": "",
    "tiktok_client_secret": "",
    "tiktok_redirect_uri": "https://example.com/callback",
    "tiktok_publish_mode": "inbox",  # "inbox" (drafts, works before app review) or "direct"
    "tiktok_privacy_level": "PUBLIC_TO_EVERYONE",
    "base_url": "http://127.0.0.1:4390",
}


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _LOCK:
        conn = get_conn()
        try:
            cur = conn.cursor()
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS oauth_tokens (
                    platform TEXT PRIMARY KEY,
                    token_json TEXT NOT NULL,
                    account_name TEXT DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS recurring_schedules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    time_hhmm TEXT NOT NULL,
                    days_json TEXT NOT NULL,
                    platforms_json TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'latest_unpublished',
                    last_triggered_date TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scheduled_jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    video_file TEXT NOT NULL,
                    title TEXT NOT NULL,
                    youtube_description TEXT NOT NULL,
                    tiktok_caption TEXT NOT NULL,
                    platforms_json TEXT NOT NULL,
                    scheduled_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    result_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    executed_at TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS publish_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    video_file TEXT NOT NULL,
                    title TEXT NOT NULL,
                    platform TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    remote_id TEXT DEFAULT '',
                    remote_url TEXT DEFAULT '',
                    message TEXT DEFAULT '',
                    trigger_source TEXT DEFAULT 'manual',
                    created_at TEXT NOT NULL
                );
                """
            )
            # Seed default settings if missing
            for k, v in DEFAULT_SETTINGS.items():
                cur.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                    (k, json.dumps(v, ensure_ascii=False)),
                )

            # Seed one helpful recurring schedule (disabled by default until user enables)
            cur.execute("SELECT COUNT(*) FROM recurring_schedules")
            if cur.fetchone()[0] == 0:
                cur.execute(
                    """
                    INSERT INTO recurring_schedules
                    (name, enabled, time_hhmm, days_json, platforms_json, mode, last_triggered_date, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "نشر يومي تلقائي — آخر فيديو من Vox Studio 3",
                        0,
                        "18:00",
                        json.dumps([0, 1, 2, 3, 4, 5, 6]),
                        json.dumps(["youtube", "tiktok"]),
                        "latest_unpublished",
                        "",
                        datetime.now().isoformat(timespec="seconds"),
                    ),
                )
            conn.commit()
        finally:
            conn.close()
    _restore_from_bootstrap_env()


def _restore_from_bootstrap_env() -> None:
    """Restores settings, OAuth tokens, and schedules from VOX_BOOTSTRAP_JSON / VOX_BOOTSTRAP_B64 if DB is fresh."""
    raw = os.environ.get("VOX_BOOTSTRAP_B64") or os.environ.get("VOX_BOOTSTRAP_JSON")
    if not raw:
        return
    try:
        if os.environ.get("VOX_BOOTSTRAP_B64"):
            raw = base64.b64decode(raw.strip()).decode("utf-8")
        data = json.loads(raw)
    except Exception as e:
        print(f"[Bootstrap Restore Error] {e}")
        return

    with _LOCK:
        conn = get_conn()
        try:
            # Only restore if no OAuth tokens exist yet (fresh ephemeral container)
            tok_count = conn.execute("SELECT COUNT(*) FROM oauth_tokens").fetchone()[0]
            if tok_count > 0:
                return

            for k, v in (data.get("settings") or {}).items():
                if k in DEFAULT_SETTINGS:
                    conn.execute(
                        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                        (k, json.dumps(v, ensure_ascii=False)),
                    )

            now = datetime.now().isoformat(timespec="seconds")
            for plat, tok in (data.get("oauth_tokens") or {}).items():
                conn.execute(
                    "INSERT OR REPLACE INTO oauth_tokens (platform, token_json, account_name, updated_at) VALUES (?, ?, ?, ?)",
                    (plat, json.dumps(tok.get("token", {}), ensure_ascii=False), tok.get("account_name", ""), now),
                )

            scheds = data.get("schedules") or []
            if scheds:
                conn.execute("DELETE FROM recurring_schedules")
                for s in scheds:
                    conn.execute(
                        """
                        INSERT INTO recurring_schedules
                        (name, enabled, time_hhmm, days_json, platforms_json, mode, last_triggered_date, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            s.get("name", "نشر يومي تلقائي"),
                            1 if s.get("enabled", True) else 0,
                            s.get("time_hhmm", "17:00"),
                            json.dumps(s.get("days", [0, 1, 2, 3, 4, 5, 6])),
                            json.dumps(s.get("platforms", ["youtube", "tiktok"])),
                            s.get("mode", "oldest_unpublished"),
                            s.get("last_triggered_date", ""),
                            now,
                        ),
                    )
            conn.commit()
            print("[Bootstrap Restore] Restored settings, tokens, and schedules from environment.")
        finally:
            conn.close()


# --- Settings ---

def get_settings() -> Dict[str, Any]:
    with _LOCK:
        conn = get_conn()
        try:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            out = dict(DEFAULT_SETTINGS)
            for r in rows:
                try:
                    out[r["key"]] = json.loads(r["value"])
                except Exception:
                    out[r["key"]] = r["value"]
            return out
        finally:
            conn.close()


def update_settings(updates: Dict[str, Any]) -> Dict[str, Any]:
    with _LOCK:
        conn = get_conn()
        try:
            for k, v in updates.items():
                if k in DEFAULT_SETTINGS:
                    conn.execute(
                        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                        (k, json.dumps(v, ensure_ascii=False)),
                    )
            conn.commit()
        finally:
            conn.close()
    _restore_from_bootstrap_env()


def _restore_from_bootstrap_env() -> None:
    """Restores settings, OAuth tokens, and schedules from VOX_BOOTSTRAP_JSON / VOX_BOOTSTRAP_B64 if DB is fresh."""
    raw = os.environ.get("VOX_BOOTSTRAP_B64") or os.environ.get("VOX_BOOTSTRAP_JSON")
    if not raw:
        return
    try:
        if os.environ.get("VOX_BOOTSTRAP_B64"):
            raw = base64.b64decode(raw.strip()).decode("utf-8")
        data = json.loads(raw)
    except Exception as e:
        print(f"[Bootstrap Restore Error] {e}")
        return

    with _LOCK:
        conn = get_conn()
        try:
            # Only restore if no OAuth tokens exist yet (fresh ephemeral container)
            tok_count = conn.execute("SELECT COUNT(*) FROM oauth_tokens").fetchone()[0]
            if tok_count > 0:
                return

            for k, v in (data.get("settings") or {}).items():
                if k in DEFAULT_SETTINGS:
                    conn.execute(
                        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                        (k, json.dumps(v, ensure_ascii=False)),
                    )

            now = datetime.now().isoformat(timespec="seconds")
            for plat, tok in (data.get("oauth_tokens") or {}).items():
                conn.execute(
                    "INSERT OR REPLACE INTO oauth_tokens (platform, token_json, account_name, updated_at) VALUES (?, ?, ?, ?)",
                    (plat, json.dumps(tok.get("token", {}), ensure_ascii=False), tok.get("account_name", ""), now),
                )

            scheds = data.get("schedules") or []
            if scheds:
                conn.execute("DELETE FROM recurring_schedules")
                for s in scheds:
                    conn.execute(
                        """
                        INSERT INTO recurring_schedules
                        (name, enabled, time_hhmm, days_json, platforms_json, mode, last_triggered_date, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            s.get("name", "نشر يومي تلقائي"),
                            1 if s.get("enabled", True) else 0,
                            s.get("time_hhmm", "17:00"),
                            json.dumps(s.get("days", [0, 1, 2, 3, 4, 5, 6])),
                            json.dumps(s.get("platforms", ["youtube", "tiktok"])),
                            s.get("mode", "oldest_unpublished"),
                            s.get("last_triggered_date", ""),
                            now,
                        ),
                    )
            conn.commit()
            print("[Bootstrap Restore] Restored settings, tokens, and schedules from environment.")
        finally:
            conn.close()
    return get_settings()


# --- OAuth Tokens ---

def save_oauth_token(platform: str, token_data: Dict[str, Any], account_name: str = "") -> None:
    with _LOCK:
        conn = get_conn()
        try:
            conn.execute(
                """
                INSERT OR REPLACE INTO oauth_tokens (platform, token_json, account_name, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    platform,
                    json.dumps(token_data, ensure_ascii=False),
                    account_name,
                    datetime.now().isoformat(timespec="seconds"),
                ),
            )
            conn.commit()
        finally:
            conn.close()
    _restore_from_bootstrap_env()


def _restore_from_bootstrap_env() -> None:
    """Restores settings, OAuth tokens, and schedules from VOX_BOOTSTRAP_JSON / VOX_BOOTSTRAP_B64 if DB is fresh."""
    raw = os.environ.get("VOX_BOOTSTRAP_B64") or os.environ.get("VOX_BOOTSTRAP_JSON")
    if not raw:
        return
    try:
        if os.environ.get("VOX_BOOTSTRAP_B64"):
            raw = base64.b64decode(raw.strip()).decode("utf-8")
        data = json.loads(raw)
    except Exception as e:
        print(f"[Bootstrap Restore Error] {e}")
        return

    with _LOCK:
        conn = get_conn()
        try:
            # Only restore if no OAuth tokens exist yet (fresh ephemeral container)
            tok_count = conn.execute("SELECT COUNT(*) FROM oauth_tokens").fetchone()[0]
            if tok_count > 0:
                return

            for k, v in (data.get("settings") or {}).items():
                if k in DEFAULT_SETTINGS:
                    conn.execute(
                        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                        (k, json.dumps(v, ensure_ascii=False)),
                    )

            now = datetime.now().isoformat(timespec="seconds")
            for plat, tok in (data.get("oauth_tokens") or {}).items():
                conn.execute(
                    "INSERT OR REPLACE INTO oauth_tokens (platform, token_json, account_name, updated_at) VALUES (?, ?, ?, ?)",
                    (plat, json.dumps(tok.get("token", {}), ensure_ascii=False), tok.get("account_name", ""), now),
                )

            scheds = data.get("schedules") or []
            if scheds:
                conn.execute("DELETE FROM recurring_schedules")
                for s in scheds:
                    conn.execute(
                        """
                        INSERT INTO recurring_schedules
                        (name, enabled, time_hhmm, days_json, platforms_json, mode, last_triggered_date, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            s.get("name", "نشر يومي تلقائي"),
                            1 if s.get("enabled", True) else 0,
                            s.get("time_hhmm", "17:00"),
                            json.dumps(s.get("days", [0, 1, 2, 3, 4, 5, 6])),
                            json.dumps(s.get("platforms", ["youtube", "tiktok"])),
                            s.get("mode", "oldest_unpublished"),
                            s.get("last_triggered_date", ""),
                            now,
                        ),
                    )
            conn.commit()
            print("[Bootstrap Restore] Restored settings, tokens, and schedules from environment.")
        finally:
            conn.close()


def get_oauth_token(platform: str) -> Optional[Dict[str, Any]]:
    with _LOCK:
        conn = get_conn()
        try:
            row = conn.execute(
                "SELECT token_json, account_name, updated_at FROM oauth_tokens WHERE platform = ?",
                (platform,),
            ).fetchone()
            if not row:
                return None
            return {
                "token": json.loads(row["token_json"]),
                "account_name": row["account_name"],
                "updated_at": row["updated_at"],
            }
        finally:
            conn.close()


def delete_oauth_token(platform: str) -> None:
    with _LOCK:
        conn = get_conn()
        try:
            conn.execute("DELETE FROM oauth_tokens WHERE platform = ?", (platform,))
            conn.commit()
        finally:
            conn.close()
    _restore_from_bootstrap_env()


def _restore_from_bootstrap_env() -> None:
    """Restores settings, OAuth tokens, and schedules from VOX_BOOTSTRAP_JSON / VOX_BOOTSTRAP_B64 if DB is fresh."""
    raw = os.environ.get("VOX_BOOTSTRAP_B64") or os.environ.get("VOX_BOOTSTRAP_JSON")
    if not raw:
        return
    try:
        if os.environ.get("VOX_BOOTSTRAP_B64"):
            raw = base64.b64decode(raw.strip()).decode("utf-8")
        data = json.loads(raw)
    except Exception as e:
        print(f"[Bootstrap Restore Error] {e}")
        return

    with _LOCK:
        conn = get_conn()
        try:
            # Only restore if no OAuth tokens exist yet (fresh ephemeral container)
            tok_count = conn.execute("SELECT COUNT(*) FROM oauth_tokens").fetchone()[0]
            if tok_count > 0:
                return

            for k, v in (data.get("settings") or {}).items():
                if k in DEFAULT_SETTINGS:
                    conn.execute(
                        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                        (k, json.dumps(v, ensure_ascii=False)),
                    )

            now = datetime.now().isoformat(timespec="seconds")
            for plat, tok in (data.get("oauth_tokens") or {}).items():
                conn.execute(
                    "INSERT OR REPLACE INTO oauth_tokens (platform, token_json, account_name, updated_at) VALUES (?, ?, ?, ?)",
                    (plat, json.dumps(tok.get("token", {}), ensure_ascii=False), tok.get("account_name", ""), now),
                )

            scheds = data.get("schedules") or []
            if scheds:
                conn.execute("DELETE FROM recurring_schedules")
                for s in scheds:
                    conn.execute(
                        """
                        INSERT INTO recurring_schedules
                        (name, enabled, time_hhmm, days_json, platforms_json, mode, last_triggered_date, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            s.get("name", "نشر يومي تلقائي"),
                            1 if s.get("enabled", True) else 0,
                            s.get("time_hhmm", "17:00"),
                            json.dumps(s.get("days", [0, 1, 2, 3, 4, 5, 6])),
                            json.dumps(s.get("platforms", ["youtube", "tiktok"])),
                            s.get("mode", "oldest_unpublished"),
                            s.get("last_triggered_date", ""),
                            now,
                        ),
                    )
            conn.commit()
            print("[Bootstrap Restore] Restored settings, tokens, and schedules from environment.")
        finally:
            conn.close()


# --- Recurring Schedules ---

def list_recurring_schedules() -> List[Dict[str, Any]]:
    with _LOCK:
        conn = get_conn()
        try:
            rows = conn.execute("SELECT * FROM recurring_schedules ORDER BY id DESC").fetchall()
            items = []
            for r in rows:
                items.append(
                    {
                        "id": r["id"],
                        "name": r["name"],
                        "enabled": bool(r["enabled"]),
                        "time_hhmm": r["time_hhmm"],
                        "days": json.loads(r["days_json"]),
                        "platforms": json.loads(r["platforms_json"]),
                        "mode": r["mode"],
                        "last_triggered_date": r["last_triggered_date"],
                        "created_at": r["created_at"],
                    }
                )
            return items
        finally:
            conn.close()


def create_recurring_schedule(
    name: str,
    time_hhmm: str,
    days: List[int],
    platforms: List[str],
    mode: str = "oldest_unpublished",
    enabled: bool = True,
) -> Dict[str, Any]:
    with _LOCK:
        conn = get_conn()
        try:
            now = datetime.now().isoformat(timespec="seconds")
            cur = conn.execute(
                """
                INSERT INTO recurring_schedules
                (name, enabled, time_hhmm, days_json, platforms_json, mode, last_triggered_date, created_at)
                VALUES (?, ?, ?, ?, ?, ?, '', ?)
                """,
                (
                    name,
                    1 if enabled else 0,
                    time_hhmm,
                    json.dumps(days),
                    json.dumps(platforms),
                    mode,
                    now,
                ),
            )
            conn.commit()
            new_id = cur.lastrowid
        finally:
            conn.close()
    for s in list_recurring_schedules():
        if s["id"] == new_id:
            return s
    return {}


def update_recurring_schedule(schedule_id: int, fields: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    with _LOCK:
        conn = get_conn()
        try:
            row = conn.execute("SELECT * FROM recurring_schedules WHERE id = ?", (schedule_id,)).fetchone()
            if not row:
                return None
            name = fields.get("name", row["name"])
            enabled = 1 if fields.get("enabled", bool(row["enabled"])) else 0
            time_hhmm = fields.get("time_hhmm", row["time_hhmm"])
            days_json = json.dumps(fields["days"]) if "days" in fields else row["days_json"]
            platforms_json = json.dumps(fields["platforms"]) if "platforms" in fields else row["platforms_json"]
            mode = fields.get("mode", row["mode"])
            last_triggered_date = fields.get("last_triggered_date", row["last_triggered_date"])
            conn.execute(
                """
                UPDATE recurring_schedules
                SET name = ?, enabled = ?, time_hhmm = ?, days_json = ?, platforms_json = ?,
                    mode = ?, last_triggered_date = ?
                WHERE id = ?
                """,
                (name, enabled, time_hhmm, days_json, platforms_json, mode, last_triggered_date, schedule_id),
            )
            conn.commit()
        finally:
            conn.close()
    _restore_from_bootstrap_env()


def _restore_from_bootstrap_env() -> None:
    """Restores settings, OAuth tokens, and schedules from VOX_BOOTSTRAP_JSON / VOX_BOOTSTRAP_B64 if DB is fresh."""
    raw = os.environ.get("VOX_BOOTSTRAP_B64") or os.environ.get("VOX_BOOTSTRAP_JSON")
    if not raw:
        return
    try:
        if os.environ.get("VOX_BOOTSTRAP_B64"):
            raw = base64.b64decode(raw.strip()).decode("utf-8")
        data = json.loads(raw)
    except Exception as e:
        print(f"[Bootstrap Restore Error] {e}")
        return

    with _LOCK:
        conn = get_conn()
        try:
            # Only restore if no OAuth tokens exist yet (fresh ephemeral container)
            tok_count = conn.execute("SELECT COUNT(*) FROM oauth_tokens").fetchone()[0]
            if tok_count > 0:
                return

            for k, v in (data.get("settings") or {}).items():
                if k in DEFAULT_SETTINGS:
                    conn.execute(
                        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                        (k, json.dumps(v, ensure_ascii=False)),
                    )

            now = datetime.now().isoformat(timespec="seconds")
            for plat, tok in (data.get("oauth_tokens") or {}).items():
                conn.execute(
                    "INSERT OR REPLACE INTO oauth_tokens (platform, token_json, account_name, updated_at) VALUES (?, ?, ?, ?)",
                    (plat, json.dumps(tok.get("token", {}), ensure_ascii=False), tok.get("account_name", ""), now),
                )

            scheds = data.get("schedules") or []
            if scheds:
                conn.execute("DELETE FROM recurring_schedules")
                for s in scheds:
                    conn.execute(
                        """
                        INSERT INTO recurring_schedules
                        (name, enabled, time_hhmm, days_json, platforms_json, mode, last_triggered_date, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            s.get("name", "نشر يومي تلقائي"),
                            1 if s.get("enabled", True) else 0,
                            s.get("time_hhmm", "17:00"),
                            json.dumps(s.get("days", [0, 1, 2, 3, 4, 5, 6])),
                            json.dumps(s.get("platforms", ["youtube", "tiktok"])),
                            s.get("mode", "oldest_unpublished"),
                            s.get("last_triggered_date", ""),
                            now,
                        ),
                    )
            conn.commit()
            print("[Bootstrap Restore] Restored settings, tokens, and schedules from environment.")
        finally:
            conn.close()
    for s in list_recurring_schedules():
        if s["id"] == schedule_id:
            return s
    return None


def delete_recurring_schedule(schedule_id: int) -> bool:
    with _LOCK:
        conn = get_conn()
        try:
            cur = conn.execute("DELETE FROM recurring_schedules WHERE id = ?", (schedule_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


# --- One-time Scheduled Jobs ---

def list_scheduled_jobs(status: Optional[str] = None) -> List[Dict[str, Any]]:
    with _LOCK:
        conn = get_conn()
        try:
            if status:
                rows = conn.execute(
                    "SELECT * FROM scheduled_jobs WHERE status = ? ORDER BY scheduled_at ASC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM scheduled_jobs ORDER BY scheduled_at DESC LIMIT 100"
                ).fetchall()
            items = []
            for r in rows:
                items.append(
                    {
                        "id": r["id"],
                        "video_file": r["video_file"],
                        "title": r["title"],
                        "youtube_description": r["youtube_description"],
                        "tiktok_caption": r["tiktok_caption"],
                        "platforms": json.loads(r["platforms_json"]),
                        "scheduled_at": r["scheduled_at"],
                        "status": r["status"],
                        "result": json.loads(r["result_json"] or "{}"),
                        "created_at": r["created_at"],
                        "executed_at": r["executed_at"],
                    }
                )
            return items
        finally:
            conn.close()


def create_scheduled_job(
    video_file: str,
    title: str,
    youtube_description: str,
    tiktok_caption: str,
    platforms: List[str],
    scheduled_at: str,
) -> Dict[str, Any]:
    with _LOCK:
        conn = get_conn()
        try:
            now = datetime.now().isoformat(timespec="seconds")
            cur = conn.execute(
                """
                INSERT INTO scheduled_jobs
                (video_file, title, youtube_description, tiktok_caption, platforms_json, scheduled_at, status, result_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'pending', '{}', ?)
                """,
                (
                    video_file,
                    title,
                    youtube_description,
                    tiktok_caption,
                    json.dumps(platforms),
                    scheduled_at,
                    now,
                ),
            )
            conn.commit()
            new_id = cur.lastrowid
        finally:
            conn.close()
    for j in list_scheduled_jobs():
        if j["id"] == new_id:
            return j
    return {}


def update_scheduled_job(job_id: int, status: str, result: Dict[str, Any]) -> None:
    with _LOCK:
        conn = get_conn()
        try:
            conn.execute(
                """
                UPDATE scheduled_jobs
                SET status = ?, result_json = ?, executed_at = ?
                WHERE id = ?
                """,
                (
                    status,
                    json.dumps(result, ensure_ascii=False),
                    datetime.now().isoformat(timespec="seconds"),
                    job_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    _restore_from_bootstrap_env()


def _restore_from_bootstrap_env() -> None:
    """Restores settings, OAuth tokens, and schedules from VOX_BOOTSTRAP_JSON / VOX_BOOTSTRAP_B64 if DB is fresh."""
    raw = os.environ.get("VOX_BOOTSTRAP_B64") or os.environ.get("VOX_BOOTSTRAP_JSON")
    if not raw:
        return
    try:
        if os.environ.get("VOX_BOOTSTRAP_B64"):
            raw = base64.b64decode(raw.strip()).decode("utf-8")
        data = json.loads(raw)
    except Exception as e:
        print(f"[Bootstrap Restore Error] {e}")
        return

    with _LOCK:
        conn = get_conn()
        try:
            # Only restore if no OAuth tokens exist yet (fresh ephemeral container)
            tok_count = conn.execute("SELECT COUNT(*) FROM oauth_tokens").fetchone()[0]
            if tok_count > 0:
                return

            for k, v in (data.get("settings") or {}).items():
                if k in DEFAULT_SETTINGS:
                    conn.execute(
                        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                        (k, json.dumps(v, ensure_ascii=False)),
                    )

            now = datetime.now().isoformat(timespec="seconds")
            for plat, tok in (data.get("oauth_tokens") or {}).items():
                conn.execute(
                    "INSERT OR REPLACE INTO oauth_tokens (platform, token_json, account_name, updated_at) VALUES (?, ?, ?, ?)",
                    (plat, json.dumps(tok.get("token", {}), ensure_ascii=False), tok.get("account_name", ""), now),
                )

            scheds = data.get("schedules") or []
            if scheds:
                conn.execute("DELETE FROM recurring_schedules")
                for s in scheds:
                    conn.execute(
                        """
                        INSERT INTO recurring_schedules
                        (name, enabled, time_hhmm, days_json, platforms_json, mode, last_triggered_date, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            s.get("name", "نشر يومي تلقائي"),
                            1 if s.get("enabled", True) else 0,
                            s.get("time_hhmm", "17:00"),
                            json.dumps(s.get("days", [0, 1, 2, 3, 4, 5, 6])),
                            json.dumps(s.get("platforms", ["youtube", "tiktok"])),
                            s.get("mode", "oldest_unpublished"),
                            s.get("last_triggered_date", ""),
                            now,
                        ),
                    )
            conn.commit()
            print("[Bootstrap Restore] Restored settings, tokens, and schedules from environment.")
        finally:
            conn.close()


def delete_scheduled_job(job_id: int) -> bool:
    with _LOCK:
        conn = get_conn()
        try:
            cur = conn.execute("DELETE FROM scheduled_jobs WHERE id = ?", (job_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


# --- Publish Logs & Published History ---

def add_publish_log(
    video_file: str,
    title: str,
    platform: str,
    mode: str,
    status: str,
    remote_id: str = "",
    remote_url: str = "",
    message: str = "",
    trigger_source: str = "manual",
) -> Dict[str, Any]:
    with _LOCK:
        conn = get_conn()
        try:
            now = datetime.now().isoformat(timespec="seconds")
            cur = conn.execute(
                """
                INSERT INTO publish_logs
                (video_file, title, platform, mode, status, remote_id, remote_url, message, trigger_source, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (video_file, title, platform, mode, status, remote_id, remote_url, message, trigger_source, now),
            )
            conn.commit()
            return {
                "id": cur.lastrowid,
                "video_file": video_file,
                "title": title,
                "platform": platform,
                "mode": mode,
                "status": status,
                "remote_id": remote_id,
                "remote_url": remote_url,
                "message": message,
                "trigger_source": trigger_source,
                "created_at": now,
            }
        finally:
            conn.close()


def list_publish_logs(limit: int = 100) -> List[Dict[str, Any]]:
    with _LOCK:
        conn = get_conn()
        try:
            rows = conn.execute(
                "SELECT * FROM publish_logs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()


def get_published_map(include_dry_run: bool = False) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """
    Returns { video_file: { 'youtube': {...}, 'tiktok': {...} } }
    for videos that have been published (status == 'success', or also 'dry_run' if include_dry_run=True).
    """
    with _LOCK:
        conn = get_conn()
        try:
            if include_dry_run:
                rows = conn.execute(
                    "SELECT * FROM publish_logs WHERE status IN ('success', 'dry_run') ORDER BY id ASC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM publish_logs WHERE status = 'success' ORDER BY id ASC"
                ).fetchall()
            out: Dict[str, Dict[str, Dict[str, Any]]] = {}
            for r in rows:
                vf = r["video_file"]
                plat = r["platform"]
                out.setdefault(vf, {})[plat] = {
                    "status": r["status"],
                    "remote_id": r["remote_id"],
                    "remote_url": r["remote_url"],
                    "created_at": r["created_at"],
                    "mode": r["mode"],
                }
            return out
        finally:
            conn.close()
