"""Persistent event logs and analytics for the Market Central operations panel."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

LOG_EVENT_TYPES = (
    "message_edit",
    "message_delete",
    "member_join",
    "member_leave",
    "voice",
    "role_change",
    "ban",
)
RETENTION_OPTIONS = (7, 30, 90, 365)


def init_audit_schema(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS audit_log_config(
            guild_id INTEGER PRIMARY KEY,
            retention_days INTEGER NOT NULL DEFAULT 90,
            weekly_channel_id INTEGER,
            last_summary_week TEXT
        );
        CREATE TABLE IF NOT EXISTS audit_log_channels(
            guild_id INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            channel_id INTEGER NOT NULL,
            PRIMARY KEY(guild_id,event_type)
        );
        CREATE TABLE IF NOT EXISTS audit_logs(
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            actor_id INTEGER,
            subject_id INTEGER,
            channel_id INTEGER,
            detail TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS audit_message_activity(
            guild_id INTEGER NOT NULL,
            hour_start TEXT NOT NULL,
            message_count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(guild_id,hour_start)
        );
        CREATE INDEX IF NOT EXISTS audit_logs_guild_created_idx
            ON audit_logs(guild_id,created_at);
        CREATE INDEX IF NOT EXISTS audit_logs_guild_type_created_idx
            ON audit_logs(guild_id,event_type,created_at);
    """)


def _connect(db_path: str | Path) -> sqlite3.Connection:
    return sqlite3.connect(db_path, timeout=10)


def _utc(value: datetime | None = None) -> datetime:
    current = value or datetime.now(UTC)
    if current.tzinfo is None:
        return current.replace(tzinfo=UTC)
    return current.astimezone(UTC)


def _trim_expired(conn: sqlite3.Connection, guild_id: int, now: datetime) -> None:
    row = conn.execute(
        "SELECT retention_days FROM audit_log_config WHERE guild_id=?", (guild_id,),
    ).fetchone()
    retention_days = int(row[0]) if row else 90
    cutoff = (now - timedelta(days=retention_days)).isoformat()
    conn.execute(
        "DELETE FROM audit_logs WHERE guild_id=? AND created_at<?", (guild_id, cutoff),
    )
    conn.execute(
        "DELETE FROM audit_message_activity WHERE guild_id=? AND hour_start<?",
        (guild_id, cutoff),
    )


def get_audit_settings(db_path: str | Path, guild_id: int) -> dict[str, Any]:
    with closing(_connect(db_path)) as conn:
        row = conn.execute(
            "SELECT retention_days,weekly_channel_id,last_summary_week "
            "FROM audit_log_config WHERE guild_id=?",
            (guild_id,),
        ).fetchone()
        channels = dict(conn.execute(
            "SELECT event_type,channel_id FROM audit_log_channels WHERE guild_id=?",
            (guild_id,),
        ).fetchall())
    return {
        "retention_days": int(row[0]) if row else 90,
        "weekly_channel_id": str(row[1]) if row and row[1] is not None else "",
        "last_summary_week": row[2] if row else None,
        "channels": {
            event_type: str(channels[event_type]) if event_type in channels else ""
            for event_type in LOG_EVENT_TYPES
        },
    }


def save_audit_settings(
    db_path: str | Path,
    guild_id: int,
    retention_days: int,
    channels: dict[str, int | None],
    weekly_channel_id: int | None,
    now: datetime | None = None,
) -> None:
    if retention_days not in RETENTION_OPTIONS:
        raise ValueError("Choose a supported log retention period.")
    if set(channels) - set(LOG_EVENT_TYPES):
        raise ValueError("Choose supported event types.")
    with closing(_connect(db_path)) as conn:
        conn.execute(
            "INSERT INTO audit_log_config(guild_id,retention_days,weekly_channel_id) "
            "VALUES(?,?,?) ON CONFLICT(guild_id) DO UPDATE SET "
            "retention_days=excluded.retention_days,weekly_channel_id=excluded.weekly_channel_id",
            (guild_id, retention_days, weekly_channel_id),
        )
        for event_type in LOG_EVENT_TYPES:
            channel_id = channels.get(event_type)
            if channel_id is None:
                conn.execute(
                    "DELETE FROM audit_log_channels WHERE guild_id=? AND event_type=?",
                    (guild_id, event_type),
                )
            else:
                conn.execute(
                    "INSERT INTO audit_log_channels(guild_id,event_type,channel_id) "
                    "VALUES(?,?,?) ON CONFLICT(guild_id,event_type) "
                    "DO UPDATE SET channel_id=excluded.channel_id",
                    (guild_id, event_type, channel_id),
                )
        _trim_expired(conn, guild_id, _utc(now))
        conn.commit()


def record_audit_event(
    db_path: str | Path,
    guild_id: int,
    event_type: str,
    detail: str,
    actor_id: int | None = None,
    subject_id: int | None = None,
    channel_id: int | None = None,
    created_at: datetime | None = None,
) -> None:
    if event_type not in LOG_EVENT_TYPES:
        raise ValueError("Choose a supported event type.")
    timestamp = _utc(created_at)
    with closing(_connect(db_path)) as conn:
        conn.execute(
            "INSERT INTO audit_logs("
            "guild_id,event_type,actor_id,subject_id,channel_id,detail,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                guild_id, event_type, actor_id, subject_id, channel_id,
                detail[:2000], timestamp.isoformat(),
            ),
        )
        _trim_expired(conn, guild_id, timestamp)
        conn.commit()


def record_message_activity(
    db_path: str | Path, guild_id: int, created_at: datetime | None = None,
) -> None:
    timestamp = _utc(created_at)
    hour_start = timestamp.replace(minute=0, second=0, microsecond=0).isoformat()
    with closing(_connect(db_path)) as conn:
        conn.execute(
            "INSERT INTO audit_message_activity(guild_id,hour_start,message_count) "
            "VALUES(?,?,1) ON CONFLICT(guild_id,hour_start) "
            "DO UPDATE SET message_count=message_count+1",
            (guild_id, hour_start),
        )
        _trim_expired(conn, guild_id, timestamp)
        conn.commit()


def get_audit_channel(
    db_path: str | Path, guild_id: int, event_type: str,
) -> int | None:
    with closing(_connect(db_path)) as conn:
        row = conn.execute(
            "SELECT channel_id FROM audit_log_channels WHERE guild_id=? AND event_type=?",
            (guild_id, event_type),
        ).fetchone()
    return int(row[0]) if row else None


def get_audit_logs(
    db_path: str | Path, guild_id: int, limit: int = 100,
) -> list[dict[str, Any]]:
    if not 1 <= limit <= 500:
        raise ValueError("Log limit must be between 1 and 500.")
    with closing(_connect(db_path)) as conn:
        _trim_expired(conn, guild_id, datetime.now(UTC))
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT event_id,event_type,actor_id,subject_id,channel_id,detail,created_at "
            "FROM audit_logs WHERE guild_id=? ORDER BY created_at DESC,event_id DESC LIMIT ?",
            (guild_id, limit),
        ).fetchall()
        conn.commit()
    return [dict(row) for row in rows]


def get_audit_export(db_path: str | Path, guild_id: int) -> list[dict[str, Any]]:
    with closing(_connect(db_path)) as conn:
        _trim_expired(conn, guild_id, datetime.now(UTC))
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT event_id,event_type,actor_id,subject_id,channel_id,detail,created_at "
            "FROM audit_logs WHERE guild_id=? ORDER BY created_at,event_id",
            (guild_id,),
        ).fetchall()
        conn.commit()
    return [dict(row) for row in rows]


def _comparison(current: int, previous: int) -> dict[str, int | float | None]:
    change = None if previous == 0 else round((current - previous) / previous * 100, 1)
    return {"current": current, "previous": previous, "change_percent": change}


def get_audit_analytics(
    db_path: str | Path, guild_id: int, guild: Any, now: datetime | None = None,
) -> dict[str, Any]:
    current = _utc(now)
    week_start = current.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start -= timedelta(days=week_start.weekday())
    previous_week = week_start - timedelta(days=7)
    two_weeks_prior = previous_week - timedelta(days=7)
    month_start = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    previous_month = (month_start - timedelta(days=1)).replace(day=1)
    month_end = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
    heatmap_start = current - timedelta(days=30)

    with closing(_connect(db_path)) as conn:
        _trim_expired(conn, guild_id, current)
        conn.commit()
        counts = conn.execute(
            "WITH activity(created_at,event_count) AS ("
            "SELECT created_at,1 FROM audit_logs WHERE guild_id=? "
            "UNION ALL SELECT hour_start,message_count FROM audit_message_activity "
            "WHERE guild_id=?"
            ") "
            "SELECT "
            "SUM(CASE WHEN created_at>=? AND created_at<? THEN event_count ELSE 0 END),"
            "SUM(CASE WHEN created_at>=? AND created_at<? THEN event_count ELSE 0 END),"
            "SUM(CASE WHEN created_at>=? AND created_at<? THEN event_count ELSE 0 END),"
            "SUM(CASE WHEN created_at>=? AND created_at<? THEN event_count ELSE 0 END),"
            "SUM(CASE WHEN created_at>=? AND created_at<? THEN event_count ELSE 0 END),"
            "SUM(CASE WHEN created_at>=? AND created_at<? THEN event_count ELSE 0 END) "
            "FROM activity",
            (
                guild_id, guild_id,
                week_start.isoformat(), current.isoformat(),
                previous_week.isoformat(), week_start.isoformat(),
                month_start.isoformat(), month_end.isoformat(),
                previous_month.isoformat(), month_start.isoformat(),
                previous_week.isoformat(), week_start.isoformat(),
                two_weeks_prior.isoformat(), previous_week.isoformat(),
            ),
        ).fetchone()
        hourly = conn.execute(
            "WITH activity(created_at,event_count) AS ("
            "SELECT created_at,1 FROM audit_logs WHERE guild_id=? "
            "UNION ALL SELECT hour_start,message_count FROM audit_message_activity "
            "WHERE guild_id=?"
            ") "
            "SELECT substr(created_at,12,2),SUM(event_count) FROM activity "
            "WHERE created_at>=? GROUP BY substr(created_at,12,2)",
            (
                guild_id, guild_id,
                heatmap_start.replace(minute=0, second=0, microsecond=0).isoformat(),
            ),
        ).fetchall()
        invite_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='community_invites'",
        ).fetchone()
        inviters = conn.execute(
            "SELECT inviter_id,COUNT(*) AS invites FROM community_invites "
            "WHERE guild_id=? AND inviter_id IS NOT NULL "
            "GROUP BY inviter_id ORDER BY invites DESC,inviter_id LIMIT 5",
            (guild_id,),
        ).fetchall() if invite_table else []

    top_inviters = []
    for inviter_id, invites in inviters:
        member = guild.get_member(int(inviter_id)) if guild else None
        top_inviters.append({
            "user_id": str(inviter_id),
            "name": member.display_name if member else f"Member {inviter_id}",
            "invites": int(invites),
        })
    hours = [0] * 24
    for hour, total in hourly:
        if hour and hour.isdecimal() and 0 <= int(hour) < 24:
            hours[int(hour)] = int(total)

    return {
        "timezone": "UTC",
        "heatmap": hours,
        "week_over_week": _comparison(int(counts[0] or 0), int(counts[1] or 0)),
        "month_over_month": _comparison(int(counts[2] or 0), int(counts[3] or 0)),
        "last_full_week": int(counts[4] or 0),
        "week_before_last": int(counts[5] or 0),
        "top_inviters": top_inviters,
        "busiest_hour": hours.index(max(hours)) if any(hours) else None,
    }


def mark_weekly_summary_sent(
    db_path: str | Path, guild_id: int, week_key: str,
) -> None:
    with closing(_connect(db_path)) as conn:
        conn.execute(
            "INSERT INTO audit_log_config(guild_id,last_summary_week) VALUES(?,?) "
            "ON CONFLICT(guild_id) DO UPDATE SET last_summary_week=excluded.last_summary_week",
            (guild_id, week_key),
        )
        conn.commit()
