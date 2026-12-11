"""Persistence helpers for dashboard scheduling and no-code automations."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from audit_service import LOG_EVENT_TYPES

MAX_PENDING_SCHEDULED_ACTIONS = 100
MAX_AUTOMATIONS_PER_GUILD = 10


def init_management_schema(db_path: str | Path) -> None:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=15)) as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS management_scheduled_actions(
                action_id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                action_type TEXT NOT NULL CHECK(action_type IN ('announcement','reminder')),
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                run_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending','sent','failed')),
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS management_scheduled_due_idx
                ON management_scheduled_actions(status,run_at);
            CREATE TABLE IF NOT EXISTS management_automations(
                automation_id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                trigger TEXT NOT NULL CHECK(trigger IN ('member_join')),
                channel_id INTEGER NOT NULL,
                content TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS management_automations_guild_idx
                ON management_automations(guild_id,enabled,trigger);
        """)
        conn.commit()


def create_scheduled_action(
    db_path: str | Path, guild_id: int, channel_id: int, action_type: str,
    title: str, content: str, run_at: datetime,
) -> int:
    if action_type not in {"announcement", "reminder"}:
        raise ValueError("Choose an announcement or reminder.")
    if run_at.tzinfo is None or run_at.utcoffset() is None:
        raise ValueError("Scheduled times must include a timezone.")
    if run_at <= datetime.now(UTC):
        raise ValueError("Choose a time in the future.")
    with closing(sqlite3.connect(db_path, timeout=15)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        pending_count = conn.execute(
            "SELECT COUNT(*) FROM management_scheduled_actions "
            "WHERE guild_id=? AND status='pending'",
            (guild_id,),
        ).fetchone()[0]
        if pending_count >= MAX_PENDING_SCHEDULED_ACTIONS:
            raise ValueError("This server already has 100 pending scheduled posts.")
        cursor = conn.execute(
            "INSERT INTO management_scheduled_actions"
            "(guild_id,channel_id,action_type,title,content,run_at,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                guild_id, channel_id, action_type, title, content,
                run_at.astimezone(UTC).isoformat(),
                datetime.now(UTC).isoformat(),
            ),
        )
        conn.commit()
        return int(cursor.lastrowid)


def list_scheduled_actions(db_path: str | Path, guild_id: int) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(db_path, timeout=15)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT action_id,channel_id,action_type,title,content,run_at,status "
            "FROM management_scheduled_actions WHERE guild_id=? "
            "ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END,run_at LIMIT 100",
            (guild_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def due_scheduled_actions(db_path: str | Path, now: datetime) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(db_path, timeout=15)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT * FROM management_scheduled_actions "
            "WHERE status='pending' AND run_at<=? ORDER BY run_at LIMIT 50",
            (now.astimezone(UTC).isoformat(),),
        ).fetchall()
    return [dict(row) for row in rows]


def finish_scheduled_action(db_path: str | Path, action_id: int, status: str) -> None:
    if status not in {"sent", "failed"}:
        raise ValueError("Invalid scheduled action status.")
    with closing(sqlite3.connect(db_path, timeout=15)) as conn:
        conn.execute(
            "UPDATE management_scheduled_actions SET status=? "
            "WHERE action_id=? AND status='pending'",
            (status, action_id),
        )
        conn.commit()


def cancel_scheduled_action(
    db_path: str | Path, guild_id: int, action_id: int,
) -> bool:
    with closing(sqlite3.connect(db_path, timeout=15)) as conn:
        cursor = conn.execute(
            "DELETE FROM management_scheduled_actions "
            "WHERE guild_id=? AND action_id=? AND status='pending'",
            (guild_id, action_id),
        )
        conn.commit()
        return cursor.rowcount == 1


def create_automation(
    db_path: str | Path, guild_id: int, channel_id: int, trigger: str, content: str,
) -> int:
    if trigger != "member_join":
        raise ValueError("That automation trigger is not supported.")
    with closing(sqlite3.connect(db_path, timeout=15)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        count = conn.execute(
            "SELECT COUNT(*) FROM management_automations WHERE guild_id=?",
            (guild_id,),
        ).fetchone()[0]
        if count >= MAX_AUTOMATIONS_PER_GUILD:
            raise ValueError("This server already has 10 automations.")
        cursor = conn.execute(
            "INSERT INTO management_automations"
            "(guild_id,trigger,channel_id,content,created_at) VALUES(?,?,?,?,?)",
            (guild_id, trigger, channel_id, content, datetime.now(UTC).isoformat()),
        )
        conn.commit()
        return int(cursor.lastrowid)


def list_automations(db_path: str | Path, guild_id: int) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(db_path, timeout=15)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT automation_id,trigger,channel_id,content,enabled "
            "FROM management_automations WHERE guild_id=? ORDER BY automation_id DESC",
            (guild_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def automations_for_trigger(
    db_path: str | Path, guild_id: int, trigger: str,
) -> list[dict[str, Any]]:
    with closing(sqlite3.connect(db_path, timeout=15)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT channel_id,content FROM management_automations "
            "WHERE guild_id=? AND trigger=? AND enabled=1",
            (guild_id, trigger),
        ).fetchall()
    return [dict(row) for row in rows]


def remove_automation(db_path: str | Path, guild_id: int, automation_id: int) -> bool:
    with closing(sqlite3.connect(db_path, timeout=15)) as conn:
        cursor = conn.execute(
            "DELETE FROM management_automations WHERE guild_id=? AND automation_id=?",
            (guild_id, automation_id),
        )
        conn.commit()
        return cursor.rowcount == 1


BACKUP_TABLE_COLUMNS = {
    "guild_config": {
        "welcome_channel_id", "welcome_message", "panel_channel_id", "panel_message_id",
        "ticket_category_id", "ticket_log_channel_id", "staff_role_id",
    },
    "community_config": {
        "levels_enabled", "levels_channel_id", "referral_channel_id", "voice_trigger_id",
        "voice_category_id", "voice_user_limit", "mod_log_channel_id", "automod_enabled",
        "partner_channel_id", "directory_channel_id", "directory_invite",
        "directory_description", "directory_last_bump", "onboarding_role_id", "intro_channel_id",
        "starboard_channel_id", "starboard_threshold", "birthday_channel_id",
    },
    "audit_log_config": {"retention_days", "weekly_channel_id", "last_summary_week"},
    "audit_log_channels": {"event_type", "channel_id"},
}


def export_guild_configuration(db_path: str | Path, guild_id: int) -> str:
    tables: dict[str, Any] = {}
    with closing(sqlite3.connect(db_path, timeout=15)) as conn:
        conn.row_factory = sqlite3.Row
        for table, allowed_columns in BACKUP_TABLE_COLUMNS.items():
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
            if not exists:
                tables[table] = []
                continue
            columns = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
            if "guild_id" not in columns:
                tables[table] = []
                continue
            selected = sorted(allowed_columns & columns)
            if not selected:
                tables[table] = []
                continue
            order = ", ".join(selected)
            rows = conn.execute(
                f"SELECT {order} FROM {table} WHERE guild_id=?",
                (guild_id,),
            ).fetchall()
            tables[table] = [dict(row) for row in rows]
    return json.dumps({
        "format": "market-central-config",
        "version": 1,
        "guild_id": str(guild_id),
        "exported_at": datetime.now(UTC).isoformat(),
        "tables": tables,
    }, ensure_ascii=False, indent=2)


def restore_guild_configuration(
    db_path: str | Path, guild_id: int, raw_backup: str,
) -> None:
    if len(raw_backup) > 16_000:
        raise ValueError("Configuration backups must be 16 KB or smaller.")
    try:
        backup = json.loads(raw_backup)
    except json.JSONDecodeError as exc:
        raise ValueError("The configuration backup is not valid JSON.") from exc
    if (
        not isinstance(backup, dict)
        or backup.get("format") != "market-central-config"
        or backup.get("version") != 1
        or backup.get("guild_id") != str(guild_id)
        or not isinstance(backup.get("tables"), dict)
    ):
        raise ValueError("This is not a supported backup for the selected server.")
    supplied_tables = backup["tables"]
    if set(supplied_tables) - set(BACKUP_TABLE_COLUMNS):
        raise ValueError("The backup contains unsupported configuration.")

    conn = sqlite3.connect(db_path, timeout=15)
    try:
        conn.execute("BEGIN IMMEDIATE")
        for table, records in supplied_tables.items():
            if not isinstance(records, list) or len(records) > 100:
                raise ValueError("The backup contains invalid configuration rows.")
            if not records:
                continue
            if any(not isinstance(record, dict) for record in records):
                raise ValueError("The backup contains invalid configuration rows.")
            columns = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            allowed = BACKUP_TABLE_COLUMNS[table] & columns
            for record in records:
                if not record:
                    raise ValueError("The backup contains empty configuration rows.")
                if set(record) - allowed:
                    raise ValueError("The backup contains unsupported configuration fields.")
                if table == "audit_log_channels" and (
                    not {"event_type", "channel_id"} <= set(record)
                    or record["event_type"] not in LOG_EVENT_TYPES
                ):
                    raise ValueError("The backup contains invalid event channel settings.")
                if any(
                    value is not None
                    and not isinstance(value, (str, int, float, bool))
                    for value in record.values()
                ):
                    raise ValueError("The backup contains invalid configuration values.")
                values = {"guild_id": guild_id, **record}
                keys = list(values)
                placeholders = ",".join("?" for _ in keys)
                if table == "audit_log_channels":
                    conn.execute(
                        "INSERT INTO audit_log_channels(guild_id,event_type,channel_id) "
                        "VALUES(?,?,?) ON CONFLICT(guild_id,event_type) "
                        "DO UPDATE SET channel_id=excluded.channel_id",
                        [values[key] for key in ("guild_id", "event_type", "channel_id")],
                    )
                else:
                    assignments = ",".join(
                        f"{key}=excluded.{key}" for key in keys if key != "guild_id"
                    )
                    conn.execute(
                        f"INSERT INTO {table}({','.join(keys)}) "
                        f"VALUES({placeholders}) ON CONFLICT(guild_id) DO UPDATE SET {assignments}",
                        list(values.values()),
                    )
        conn.commit()
    except (sqlite3.Error, ValueError):
        conn.rollback()
        raise
    finally:
        conn.close()
