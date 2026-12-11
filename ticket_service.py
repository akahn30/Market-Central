"""Persistence helpers for support tickets."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


@contextmanager
def connect_ticket_db(db_path: str | Path) -> Iterator[sqlite3.Connection]:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_ticket_schema(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS tickets(
            ticket_id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id INTEGER NOT NULL,
            channel_id INTEGER NOT NULL UNIQUE,
            opener_id INTEGER NOT NULL,
            subject TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL,
            closed_at TEXT,
            category TEXT NOT NULL DEFAULT 'General',
            claimed_by INTEGER,
            claimed_by_name TEXT,
            closed_by INTEGER,
            rating INTEGER,
            rating_comment TEXT,
            rating_message_id INTEGER,
            transcript_saved_at TEXT
        );
        CREATE INDEX IF NOT EXISTS tickets_open_idx
            ON tickets(guild_id,opener_id,status);
        CREATE TABLE IF NOT EXISTS ticket_categories(
            guild_id INTEGER NOT NULL,
            name TEXT NOT NULL COLLATE NOCASE,
            created_at TEXT NOT NULL,
            PRIMARY KEY(guild_id,name)
        );
        CREATE TABLE IF NOT EXISTS ticket_transcripts(
            ticket_id INTEGER PRIMARY KEY,
            transcript TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
    """)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(tickets)")}
    migrations = {
        "category": "TEXT NOT NULL DEFAULT 'General'",
        "claimed_by": "INTEGER",
        "claimed_by_name": "TEXT",
        "closed_by": "INTEGER",
        "rating": "INTEGER",
        "rating_comment": "TEXT",
        "rating_message_id": "INTEGER",
        "transcript_saved_at": "TEXT",
    }
    for column, definition in migrations.items():
        if column not in columns:
            conn.execute(f"ALTER TABLE tickets ADD COLUMN {column} {definition}")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS tickets_dashboard_idx ON tickets(guild_id,status,created_at)"
    )


def list_ticket_categories(db_path: str | Path, guild_id: int) -> list[str]:
    with connect_ticket_db(db_path) as conn:
        rows = conn.execute(
            "SELECT name FROM ticket_categories WHERE guild_id=? ORDER BY name COLLATE NOCASE",
            (guild_id,),
        ).fetchall()
    return [str(row["name"]) for row in rows]


def add_ticket_category(db_path: str | Path, guild_id: int, name: str) -> None:
    cleaned = name.strip()
    if not 1 <= len(cleaned) <= 50:
        raise ValueError("Category names must contain 1 to 50 characters.")
    with connect_ticket_db(db_path) as conn:
        count = conn.execute(
            "SELECT COUNT(*) FROM ticket_categories WHERE guild_id=?",
            (guild_id,),
        ).fetchone()[0]
        if count >= 25:
            raise ValueError("A server can have at most 25 ticket categories.")
        cursor = conn.execute(
            "INSERT OR IGNORE INTO ticket_categories(guild_id,name,created_at) VALUES(?,?,?)",
            (guild_id, cleaned, datetime.now(timezone.utc).isoformat()),
        )
        if cursor.rowcount == 0:
            raise ValueError("That ticket category already exists.")


def remove_ticket_category(db_path: str | Path, guild_id: int, name: str) -> bool:
    with connect_ticket_db(db_path) as conn:
        cursor = conn.execute(
            "DELETE FROM ticket_categories WHERE guild_id=? AND name=?",
            (guild_id, name.strip()),
        )
    return cursor.rowcount > 0


def find_ticket_by_id(db_path: str | Path, guild_id: int, ticket_id: int) -> dict[str, Any] | None:
    with connect_ticket_db(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM tickets WHERE guild_id=? AND ticket_id=?",
            (guild_id, ticket_id),
        ).fetchone()
    return dict(row) if row else None


def list_tickets(
    db_path: str | Path,
    guild_id: int,
    status: str = "open",
    search: str = "",
    category: str = "",
    limit: int = 100,
) -> list[dict[str, Any]]:
    conditions = ["guild_id=?"]
    values: list[Any] = [guild_id]
    if status in {"open", "closed"}:
        conditions.append("status=?")
        values.append(status)
    if category:
        conditions.append("category=?")
        values.append(category)
    if search:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append("(subject LIKE ? ESCAPE '\\' OR CAST(opener_id AS TEXT) LIKE ?)")
        values.extend((f"%{escaped}%", f"%{escaped}%"))
    values.append(max(1, min(int(limit), 200)))
    with connect_ticket_db(db_path) as conn:
        rows = conn.execute(
            "SELECT ticket_id,guild_id,channel_id,opener_id,subject,status,created_at,closed_at,"
            "category,claimed_by,claimed_by_name,rating,transcript_saved_at "
            f"FROM tickets WHERE {' AND '.join(conditions)} "
            "ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, created_at DESC LIMIT ?",
            values,
        ).fetchall()
    return [dict(row) for row in rows]


def claim_ticket(
    db_path: str | Path, guild_id: int, ticket_id: int, user_id: int | None, user_name: str,
) -> None:
    with connect_ticket_db(db_path) as conn:
        row = conn.execute(
            "SELECT status,claimed_by,claimed_by_name FROM tickets "
            "WHERE guild_id=? AND ticket_id=?",
            (guild_id, ticket_id),
        ).fetchone()
        if not row or row["status"] != "open":
            raise ValueError("Only open tickets can be claimed.")
        if row["claimed_by"] is not None or row["claimed_by_name"] is not None:
            if row["claimed_by"] == user_id and row["claimed_by_name"] == user_name:
                return
            raise ValueError("This ticket is already claimed.")
        conn.execute(
            "UPDATE tickets SET claimed_by=?,claimed_by_name=? WHERE guild_id=? AND ticket_id=?",
            (user_id, user_name[:100], guild_id, ticket_id),
        )


def release_ticket(db_path: str | Path, guild_id: int, ticket_id: int) -> None:
    with connect_ticket_db(db_path) as conn:
        cursor = conn.execute(
            "UPDATE tickets SET claimed_by=NULL,claimed_by_name=NULL "
            "WHERE guild_id=? AND ticket_id=? AND status='open'",
            (guild_id, ticket_id),
        )
        if not cursor.rowcount:
            raise ValueError("Only open tickets can be unclaimed.")


def save_ticket_transcript(db_path: str | Path, ticket_id: int, transcript: str) -> None:
    created_at = datetime.now(timezone.utc).isoformat()
    with connect_ticket_db(db_path) as conn:
        conn.execute(
            "INSERT INTO ticket_transcripts(ticket_id,transcript,created_at) VALUES(?,?,?) "
            "ON CONFLICT(ticket_id) DO UPDATE SET transcript=excluded.transcript,"
            "created_at=excluded.created_at",
            (ticket_id, transcript, created_at),
        )
        conn.execute(
            "UPDATE tickets SET transcript_saved_at=? WHERE ticket_id=?",
            (created_at, ticket_id),
        )


def get_ticket_transcript(db_path: str | Path, ticket_id: int) -> str | None:
    with connect_ticket_db(db_path) as conn:
        row = conn.execute(
            "SELECT transcript FROM ticket_transcripts WHERE ticket_id=?",
            (ticket_id,),
        ).fetchone()
    return str(row["transcript"]) if row else None


def mark_ticket_closed(
    db_path: str | Path, guild_id: int, ticket_id: int, closed_by: int | None,
) -> None:
    with connect_ticket_db(db_path) as conn:
        cursor = conn.execute(
            "UPDATE tickets SET status='closed',closed_at=?,closed_by=? "
            "WHERE guild_id=? AND ticket_id=? AND status='open'",
            (datetime.now(timezone.utc).isoformat(), closed_by, guild_id, ticket_id),
        )
        if not cursor.rowcount:
            raise ValueError("This ticket is already closed.")


def set_ticket_rating(
    db_path: str | Path, guild_id: int, ticket_id: int, opener_id: int,
    rating: int, comment: str = "",
) -> bool:
    if not 1 <= rating <= 5:
        raise ValueError("Ratings must be between 1 and 5.")
    with connect_ticket_db(db_path) as conn:
        cursor = conn.execute(
            "UPDATE tickets SET rating=?,rating_comment=? "
            "WHERE guild_id=? AND ticket_id=? AND opener_id=? AND status='closed' AND rating IS NULL",
            (rating, comment.strip()[:500], guild_id, ticket_id, opener_id),
        )
    return cursor.rowcount > 0


def tickets_waiting_for_rating(db_path: str | Path) -> list[tuple[int, int]]:
    with connect_ticket_db(db_path) as conn:
        rows = conn.execute(
            "SELECT ticket_id,rating_message_id FROM tickets "
            "WHERE status='closed' AND rating IS NULL AND rating_message_id IS NOT NULL",
        ).fetchall()
    return [(int(row["ticket_id"]), int(row["rating_message_id"])) for row in rows]
