"""SQLite-backed marketplace domain services for Market Central.

This module deliberately contains no Discord API calls so marketplace rules can be
unit-tested independently from the gateway and interactions layer.
"""
from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


@contextmanager
def _connection(db_path: str | Path):
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=20)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        yield conn
        conn.commit()
    finally:
        conn.close()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _audit(conn: sqlite3.Connection, guild_id: int, actor_id: int,
           action: str, object_type: str, object_id: int | str,
           details: str = "") -> None:
    conn.execute(
        "INSERT INTO market_audit_events(guild_id,actor_id,action,object_type,object_id,details,created_at) "
        "VALUES(?,?,?,?,?,?,?)",
        (guild_id, actor_id, action, object_type, str(object_id), details[:500], _now()),
    )


def init_marketplace_db(db_path: str | Path) -> None:
    with _connection(db_path) as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS market_settings (
                guild_id INTEGER PRIMARY KEY,
                listing_channel_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS seller_profiles (
                guild_id INTEGER NOT NULL,
                seller_id INTEGER NOT NULL,
                bio TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'registered',
                verified_at TEXT,
                verified_by INTEGER,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(guild_id, seller_id),
                CHECK(status IN ('registered','pending','verified','rejected','suspended'))
            );
            CREATE TABLE IF NOT EXISTS market_listings (
                listing_id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                seller_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                price_cents INTEGER NOT NULL,
                currency TEXT NOT NULL DEFAULT 'USD',
                description TEXT NOT NULL,
                image_url TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                buyer_id INTEGER,
                sale_confirmed_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                expires_at TEXT,
                views INTEGER NOT NULL DEFAULT 0,
                channel_id INTEGER,
                message_id INTEGER,
                card_sync_pending INTEGER NOT NULL DEFAULT 0,
                CHECK(status IN ('draft','active','pending_sale','sold','archived','expired')),
                CHECK(price_cents >= 0)
            );
            CREATE INDEX IF NOT EXISTS market_listings_browse_idx
                ON market_listings(guild_id,status,created_at);
            CREATE INDEX IF NOT EXISTS market_listings_seller_idx
                ON market_listings(guild_id,seller_id,status);
            CREATE TABLE IF NOT EXISTS listing_favorites (
                guild_id INTEGER NOT NULL,
                listing_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY(guild_id,listing_id,user_id),
                FOREIGN KEY(listing_id) REFERENCES market_listings(listing_id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS listing_reports (
                report_id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                listing_id INTEGER NOT NULL,
                seller_id INTEGER NOT NULL,
                reporter_id INTEGER NOT NULL,
                reason TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                reviewed_by INTEGER,
                review_note TEXT,
                reviewed_at TEXT,
                UNIQUE(guild_id,listing_id,reporter_id),
                CHECK(status IN ('pending','reviewing','resolved','dismissed')),
                FOREIGN KEY(listing_id) REFERENCES market_listings(listing_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS listing_reports_queue_idx
                ON listing_reports(guild_id,status,created_at);
            CREATE TABLE IF NOT EXISTS seller_reviews (
                review_id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                seller_id INTEGER NOT NULL,
                reviewer_id INTEGER NOT NULL,
                listing_id INTEGER NOT NULL,
                rating INTEGER NOT NULL,
                comment TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(guild_id,listing_id,reviewer_id),
                CHECK(rating BETWEEN 1 AND 5),
                FOREIGN KEY(listing_id) REFERENCES market_listings(listing_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS seller_reviews_profile_idx
                ON seller_reviews(guild_id,seller_id);
            CREATE TABLE IF NOT EXISTS seller_verification_history (
                history_id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                seller_id INTEGER NOT NULL,
                reviewer_id INTEGER NOT NULL,
                decision TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                CHECK(decision IN ('verified','rejected','suspended','reinstated'))
            );
            CREATE TABLE IF NOT EXISTS market_audit_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                actor_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                object_type TEXT NOT NULL,
                object_id TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS market_audit_recent_idx
                ON market_audit_events(guild_id,created_at);
        """)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(market_listings)")}
        if "card_sync_pending" not in columns:
            conn.execute("ALTER TABLE market_listings ADD COLUMN card_sync_pending INTEGER NOT NULL DEFAULT 0")


def set_market_channel(db_path: str | Path, guild_id: int, channel_id: int, actor_id: int = 0) -> None:
    with _connection(db_path) as conn:
        conn.execute(
            "INSERT INTO market_settings(guild_id,listing_channel_id) VALUES(?,?) "
            "ON CONFLICT(guild_id) DO UPDATE SET listing_channel_id=excluded.listing_channel_id",
            (guild_id, channel_id),
        )
        _audit(conn, guild_id, actor_id, "configure_channel", "channel", channel_id)


def get_market_channel(db_path: str | Path, guild_id: int) -> int | None:
    with _connection(db_path) as conn:
        row = conn.execute(
            "SELECT listing_channel_id FROM market_settings WHERE guild_id=?", (guild_id,)
        ).fetchone()
    return int(row[0]) if row and row[0] is not None else None


def register_seller(db_path: str | Path, guild_id: int, seller_id: int, bio: str) -> dict[str, Any]:
    bio = bio.strip()
    if len(bio) > 500:
        raise ValueError("Seller bios must be 500 characters or fewer.")
    now = _now()
    with _connection(db_path) as conn:
        conn.execute(
            "INSERT INTO seller_profiles(guild_id,seller_id,bio,status,created_at,updated_at) "
            "VALUES(?,?,?,'registered',?,?) "
            "ON CONFLICT(guild_id,seller_id) DO UPDATE SET bio=excluded.bio,updated_at=excluded.updated_at",
            (guild_id, seller_id, bio, now, now),
        )
        _audit(conn, guild_id, seller_id, "seller_registered", "seller", seller_id)
    return get_seller_profile(db_path, guild_id, seller_id) or {}


def request_seller_verification(db_path: str | Path, guild_id: int,
                                seller_id: int) -> dict[str, Any]:
    with _connection(db_path) as conn:
        row = conn.execute(
            "SELECT status FROM seller_profiles WHERE guild_id=? AND seller_id=?",
            (guild_id, seller_id),
        ).fetchone()
        if row is None:
            raise ValueError("Register a seller profile before requesting verification.")
        if row["status"] == "suspended":
            raise ValueError("Suspended seller profiles cannot request verification.")
        if row["status"] == "verified":
            raise ValueError("This seller is already verified.")
        conn.execute(
            "UPDATE seller_profiles SET status='pending',updated_at=? WHERE guild_id=? AND seller_id=?",
            (_now(), guild_id, seller_id),
        )
        _audit(conn, guild_id, seller_id, "verification_requested", "seller", seller_id)
    return get_seller_profile(db_path, guild_id, seller_id) or {}


def review_seller_verification(db_path: str | Path, guild_id: int, seller_id: int,
                               reviewer_id: int, decision: str, note: str = "") -> dict[str, Any]:
    allowed = {"verified", "rejected", "suspended", "reinstated"}
    if decision not in allowed:
        raise ValueError("Unsupported verification decision.")
    with _connection(db_path) as conn:
        row = conn.execute(
            "SELECT status FROM seller_profiles WHERE guild_id=? AND seller_id=?",
            (guild_id, seller_id),
        ).fetchone()
        if row is None:
            raise ValueError("That member has not registered a seller profile.")
        if decision in {"verified", "rejected"} and row["status"] != "pending":
            raise ValueError("There is no pending verification request for this seller.")
        if decision == "reinstated" and row["status"] != "suspended":
            raise ValueError("Only suspended seller profiles can be reinstated.")
        verified_at = _now() if decision == "verified" else None
        verified_by = reviewer_id if decision == "verified" else None
        status = "registered" if decision == "reinstated" else decision
        conn.execute(
            "UPDATE seller_profiles SET status=?,verified_at=?,verified_by=?,updated_at=? "
            "WHERE guild_id=? AND seller_id=?",
            (status, verified_at, verified_by, _now(), guild_id, seller_id),
        )
        conn.execute(
            "INSERT INTO seller_verification_history(guild_id,seller_id,reviewer_id,decision,note,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (guild_id, seller_id, reviewer_id, decision, note[:500], _now()),
        )
        _audit(conn, guild_id, reviewer_id, "seller_verification_reviewed", "seller", seller_id,
               f"decision={decision}; note={note[:300]}")
    return get_seller_profile(db_path, guild_id, seller_id) or {}


def _price_to_cents(price: str | Decimal | int | float) -> int:
    try:
        amount = Decimal(str(price)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        raise ValueError("Enter a valid price, such as 12.50.") from None
    if not amount.is_finite() or amount < 0 or amount > Decimal("99999999.99"):
        raise ValueError("Price must be between 0 and 99,999,999.99.")
    return int(amount * 100)


def validate_image_url(image_url: str | None) -> str | None:
    if image_url is None or not image_url.strip():
        return None
    value = image_url.strip()
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Image links must be complete http or https URLs.")
    if len(value) > 500:
        raise ValueError("Image links must be 500 characters or fewer.")
    return value


def create_listing(db_path: str | Path, guild_id: int, seller_id: int,
                   title: str, category: str, price: str | Decimal | int | float,
                   description: str, image_url: str | None = None,
                   expires_days: int | None = 30) -> dict[str, Any]:
    title, category, description = title.strip(), category.strip(), description.strip()
    if not title or len(title) > 100:
        raise ValueError("Listing titles must contain 1 to 100 characters.")
    if not category or len(category) > 40:
        raise ValueError("Categories must contain 1 to 40 characters.")
    if not description or len(description) > 1500:
        raise ValueError("Descriptions must contain 1 to 1,500 characters.")
    if expires_days is not None and not 1 <= expires_days <= 90:
        raise ValueError("Listing expiration must be between 1 and 90 days.")
    image_url = validate_image_url(image_url)
    price_cents = _price_to_cents(price)
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    expires_at = (now_dt + timedelta(days=expires_days)).isoformat() if expires_days else None
    with _connection(db_path) as conn:
        seller = conn.execute(
            "SELECT status FROM seller_profiles WHERE guild_id=? AND seller_id=?",
            (guild_id, seller_id),
        ).fetchone()
        if seller is None:
            raise ValueError("Register with /seller register before publishing a listing.")
        if seller["status"] in {"suspended", "rejected"}:
            raise ValueError("This seller profile is not allowed to publish listings.")
        cursor = conn.execute(
            "INSERT INTO market_listings(guild_id,seller_id,title,category,price_cents,currency,description,"
            "image_url,status,created_at,updated_at,expires_at) VALUES(?,?,?,?,?,'USD',?,?,'active',?,?,?)",
            (guild_id, seller_id, title, category, price_cents, description,
             image_url, now, now, expires_at),
        )
        listing_id = int(cursor.lastrowid)
        _audit(conn, guild_id, seller_id, "listing_created", "listing", listing_id, title)
    return get_listing(db_path, guild_id, listing_id) or {}


def get_listing(db_path: str | Path, guild_id: int, listing_id: int) -> dict[str, Any] | None:
    with _connection(db_path) as conn:
        row = conn.execute(
            "SELECT l.*,s.status AS seller_status FROM market_listings l "
            "LEFT JOIN seller_profiles s ON s.guild_id=l.guild_id AND s.seller_id=l.seller_id "
            "WHERE l.guild_id=? AND l.listing_id=?", (guild_id, listing_id),
        ).fetchone()
    return dict(row) if row else None


def update_listing(db_path: str | Path, guild_id: int, listing_id: int,
                   actor_id: int, **changes: Any) -> dict[str, Any]:
    allowed = {"title", "category", "price", "description", "image_url"}
    updates = {key: value for key, value in changes.items() if key in allowed and value is not None}
    if not updates:
        raise ValueError("Provide at least one listing field to update.")
    row = get_listing(db_path, guild_id, listing_id)
    if row is None:
        raise ValueError("Listing not found.")
    if row["seller_id"] != actor_id:
        raise PermissionError("Only the listing owner can edit this listing.")
    if row["status"] != "active":
        raise ValueError("Only active listings can be edited.")
    assignments: list[str] = []
    values: list[Any] = []
    for key, value in updates.items():
        if key == "title":
            value = str(value).strip()
            if not 1 <= len(value) <= 100:
                raise ValueError("Listing titles must contain 1 to 100 characters.")
            db_key = "title"
        elif key == "category":
            value = str(value).strip()
            if not 1 <= len(value) <= 40:
                raise ValueError("Categories must contain 1 to 40 characters.")
            db_key = "category"
        elif key == "price":
            value = _price_to_cents(value)
            db_key = "price_cents"
        elif key == "description":
            value = str(value).strip()
            if not 1 <= len(value) <= 1500:
                raise ValueError("Descriptions must contain 1 to 1,500 characters.")
            db_key = "description"
        else:
            value = validate_image_url(value)
            db_key = "image_url"
        assignments.append(f"{db_key}=?")
        values.append(value)
    assignments.append("updated_at=?")
    values.extend([_now(), guild_id, listing_id])
    with _connection(db_path) as conn:
        conn.execute(
            f"UPDATE market_listings SET {', '.join(assignments)} WHERE guild_id=? AND listing_id=?",
            values,
        )
        _audit(conn, guild_id, actor_id, "listing_updated", "listing", listing_id,
               ",".join(updates.keys()))
    return get_listing(db_path, guild_id, listing_id) or {}


def set_listing_message(db_path: str | Path, guild_id: int, listing_id: int,
                        channel_id: int, message_id: int) -> bool:
    with _connection(db_path) as conn:
        cursor = conn.execute(
            "UPDATE market_listings SET channel_id=?,message_id=?,updated_at=? "
            "WHERE guild_id=? AND listing_id=?",
            (channel_id, message_id, _now(), guild_id, listing_id),
        )
        return cursor.rowcount == 1


def delete_listing(db_path: str | Path, guild_id: int, listing_id: int, actor_id: int) -> None:
    with _connection(db_path) as conn:
        conn.execute("DELETE FROM market_listings WHERE guild_id=? AND listing_id=?",
                     (guild_id, listing_id))
        _audit(conn, guild_id, actor_id, "listing_publish_rolled_back", "listing", listing_id)


def close_listing(db_path: str | Path, guild_id: int, listing_id: int,
                  actor_id: int) -> dict[str, Any]:
    row = get_listing(db_path, guild_id, listing_id)
    if row is None:
        raise ValueError("Listing not found.")
    if row["seller_id"] != actor_id:
        raise PermissionError("Only the listing owner can archive this listing.")
    if row["status"] not in {"active", "pending_sale"}:
        raise ValueError("Only active or pending-sale listings can be archived.")
    with _connection(db_path) as conn:
        conn.execute(
            "UPDATE market_listings SET status='archived',updated_at=? WHERE guild_id=? AND listing_id=?",
            (_now(), guild_id, listing_id),
        )
        _audit(conn, guild_id, actor_id, "listing_archived", "listing", listing_id)
    return get_listing(db_path, guild_id, listing_id) or {}


def mark_listing_pending_sale(db_path: str | Path, guild_id: int, listing_id: int,
                              seller_id: int, buyer_id: int) -> dict[str, Any]:
    if seller_id == buyer_id:
        raise ValueError("A seller cannot mark themselves as the buyer.")
    with _connection(db_path) as conn:
        row = conn.execute(
            "SELECT seller_id,status FROM market_listings WHERE guild_id=? AND listing_id=?",
            (guild_id, listing_id),
        ).fetchone()
        if row is None:
            raise ValueError("Listing not found.")
        if row["seller_id"] != seller_id:
            raise PermissionError("Only the listing owner can mark a sale as pending.")
        if row["status"] != "active":
            raise ValueError("Only active listings can be marked as pending sale.")
        conn.execute(
            "UPDATE market_listings SET status='pending_sale',buyer_id=?,updated_at=? "
            "WHERE guild_id=? AND listing_id=?",
            (buyer_id, _now(), guild_id, listing_id),
        )
        _audit(conn, guild_id, seller_id, "sale_confirmation_requested", "listing", listing_id,
               f"buyer_id={buyer_id}")
    return get_listing(db_path, guild_id, listing_id) or {}


def confirm_listing_sale(db_path: str | Path, guild_id: int, listing_id: int,
                         buyer_id: int) -> dict[str, Any]:
    with _connection(db_path) as conn:
        row = conn.execute(
            "SELECT buyer_id,status FROM market_listings WHERE guild_id=? AND listing_id=?",
            (guild_id, listing_id),
        ).fetchone()
        if row is None:
            raise ValueError("Listing not found.")
        if row["status"] != "pending_sale" or row["buyer_id"] != buyer_id:
            raise PermissionError("Only the buyer selected by the seller can confirm this pending sale.")
        confirmed_at = _now()
        conn.execute(
            "UPDATE market_listings SET status='sold',sale_confirmed_at=?,updated_at=? "
            "WHERE guild_id=? AND listing_id=?",
            (confirmed_at, confirmed_at, guild_id, listing_id),
        )
        _audit(conn, guild_id, buyer_id, "sale_confirmed_by_buyer", "listing", listing_id)
    return get_listing(db_path, guild_id, listing_id) or {}


def expire_listings(db_path: str | Path, guild_id: int) -> list[dict[str, Any]]:
    now = _now()
    with _connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM market_listings WHERE guild_id=? AND status='active' "
            "AND expires_at IS NOT NULL AND expires_at<=?",
            (guild_id, now),
        ).fetchall()
        expired = [dict(row) for row in rows]
        conn.execute(
            "UPDATE market_listings SET status='expired',card_sync_pending=1,updated_at=? "
            "WHERE guild_id=? AND status='active' AND expires_at IS NOT NULL AND expires_at<=?",
            (now, guild_id, now),
        )
        for row in expired:
            _audit(conn, guild_id, 0, "listing_expired", "listing", row["listing_id"])
    for row in expired:
        row["status"] = "expired"
        row["updated_at"] = now
        row["card_sync_pending"] = 1
    return expired


def list_pending_expired_card_updates(db_path: str | Path, guild_id: int,
                                       limit: int = 100) -> list[dict[str, Any]]:
    """Return expired listings whose public Discord message still needs an update."""
    with _connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM market_listings WHERE guild_id=? AND status='expired' "
            "AND card_sync_pending=1 AND channel_id IS NOT NULL AND message_id IS NOT NULL "
            "ORDER BY updated_at ASC LIMIT ?",
            (guild_id, max(1, min(int(limit), 500))),
        ).fetchall()
    return [dict(row) for row in rows]


def mark_listing_card_synced(db_path: str | Path, guild_id: int, listing_id: int) -> bool:
    with _connection(db_path) as conn:
        cursor = conn.execute(
            "UPDATE market_listings SET card_sync_pending=0 WHERE guild_id=? AND listing_id=?",
            (guild_id, listing_id),
        )
        return cursor.rowcount == 1


def search_listings(db_path: str | Path, guild_id: int, query: str | None = None,
                    category: str | None = None, sort: str = "newest",
                    limit: int = 25) -> list[dict[str, Any]]:
    sort_columns = {
        "newest": "created_at DESC,listing_id DESC",
        "oldest": "created_at ASC,listing_id ASC",
        "price_low": "price_cents ASC,created_at DESC",
        "price_high": "price_cents DESC,created_at DESC",
        "popular": "views DESC,created_at DESC",
    }
    if sort not in sort_columns:
        raise ValueError("Unsupported listing sort order.")
    limit = max(1, min(int(limit), 50))
    clauses = ["guild_id=?", "status='active'"]
    values: list[Any] = [guild_id]
    if category and category.strip():
        clauses.append("LOWER(category)=LOWER(?)")
        values.append(category.strip())
    if query and query.strip():
        clauses.append("(LOWER(title) LIKE ? OR LOWER(description) LIKE ? OR LOWER(category) LIKE ?)")
        token = f"%{query.strip().lower()}%"
        values.extend([token, token, token])
    clauses.append("(expires_at IS NULL OR expires_at>?)")
    values.append(_now())
    with _connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM market_listings WHERE " + " AND ".join(clauses) +
            " ORDER BY " + sort_columns[sort] + " LIMIT ?", (*values, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def increment_listing_views(db_path: str | Path, guild_id: int, listing_id: int) -> None:
    with _connection(db_path) as conn:
        conn.execute(
            "UPDATE market_listings SET views=views+1 WHERE guild_id=? AND listing_id=? AND status='active'",
            (guild_id, listing_id),
        )


def toggle_favorite(db_path: str | Path, guild_id: int, listing_id: int,
                    user_id: int) -> bool:
    with _connection(db_path) as conn:
        listing = conn.execute(
            "SELECT status FROM market_listings WHERE guild_id=? AND listing_id=?",
            (guild_id, listing_id),
        ).fetchone()
        if listing is None or listing["status"] != "active":
            raise ValueError("Only active listings can be saved.")
        existing = conn.execute(
            "SELECT 1 FROM listing_favorites WHERE guild_id=? AND listing_id=? AND user_id=?",
            (guild_id, listing_id, user_id),
        ).fetchone()
        if existing:
            conn.execute(
                "DELETE FROM listing_favorites WHERE guild_id=? AND listing_id=? AND user_id=?",
                (guild_id, listing_id, user_id),
            )
            _audit(conn, guild_id, user_id, "listing_unsaved", "listing", listing_id)
            return False
        conn.execute(
            "INSERT INTO listing_favorites(guild_id,listing_id,user_id,created_at) VALUES(?,?,?,?)",
            (guild_id, listing_id, user_id, _now()),
        )
        _audit(conn, guild_id, user_id, "listing_saved", "listing", listing_id)
        return True


def list_favorites(db_path: str | Path, guild_id: int, user_id: int) -> list[dict[str, Any]]:
    with _connection(db_path) as conn:
        rows = conn.execute(
            "SELECT l.* FROM listing_favorites f JOIN market_listings l "
            "ON l.listing_id=f.listing_id WHERE f.guild_id=? AND f.user_id=? "
            "ORDER BY f.created_at DESC LIMIT 25", (guild_id, user_id),
        ).fetchall()
    return [dict(row) for row in rows]


def report_listing(db_path: str | Path, guild_id: int, listing_id: int,
                   reporter_id: int, reason: str, details: str = "") -> int:
    reason, details = reason.strip(), details.strip()
    if not 1 <= len(reason) <= 100 or len(details) > 1000:
        raise ValueError("Provide a report reason (1-100 characters) and details (up to 1,000 characters).")
    with _connection(db_path) as conn:
        listing = conn.execute(
            "SELECT seller_id,status FROM market_listings WHERE guild_id=? AND listing_id=?",
            (guild_id, listing_id),
        ).fetchone()
        if listing is None or listing["status"] != "active":
            raise ValueError("That active listing could not be found.")
        if listing["seller_id"] == reporter_id:
            raise ValueError("You cannot report your own listing.")
        try:
            cursor = conn.execute(
                "INSERT INTO listing_reports(guild_id,listing_id,seller_id,reporter_id,reason,details,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (guild_id, listing_id, listing["seller_id"], reporter_id, reason, details, _now()),
            )
        except sqlite3.IntegrityError:
            raise ValueError("You have already reported this listing. Staff will review the existing report.") from None
        report_id = int(cursor.lastrowid)
        _audit(conn, guild_id, reporter_id, "listing_reported", "report", report_id,
               f"listing_id={listing_id}; reason={reason}")
    return report_id


def list_pending_reports(db_path: str | Path, guild_id: int, limit: int = 10) -> list[dict[str, Any]]:
    with _connection(db_path) as conn:
        rows = conn.execute(
            "SELECT r.*,l.title AS listing_title,l.status AS listing_status "
            "FROM listing_reports r JOIN market_listings l ON l.listing_id=r.listing_id "
            "WHERE r.guild_id=? AND r.status IN ('pending','reviewing') "
            "ORDER BY r.created_at ASC LIMIT ?",
            (guild_id, max(1, min(limit, 25))),
        ).fetchall()
    return [dict(row) for row in rows]


def review_report(db_path: str | Path, guild_id: int, report_id: int,
                  reviewer_id: int, decision: str, note: str = "") -> dict[str, Any]:
    if decision not in {"resolved", "dismissed", "reviewing"}:
        raise ValueError("Unsupported report decision.")
    with _connection(db_path) as conn:
        row = conn.execute(
            "SELECT status FROM listing_reports WHERE guild_id=? AND report_id=?",
            (guild_id, report_id),
        ).fetchone()
        if row is None:
            raise ValueError("Report not found.")
        conn.execute(
            "UPDATE listing_reports SET status=?,reviewed_by=?,review_note=?,reviewed_at=? "
            "WHERE guild_id=? AND report_id=?",
            (decision, reviewer_id, note[:500], _now(), guild_id, report_id),
        )
        _audit(conn, guild_id, reviewer_id, "listing_report_reviewed", "report", report_id,
               f"decision={decision}; note={note[:300]}")
        updated = conn.execute(
            "SELECT * FROM listing_reports WHERE guild_id=? AND report_id=?",
            (guild_id, report_id),
        ).fetchone()
    return dict(updated)


def review_seller(db_path: str | Path, guild_id: int, seller_id: int,
                  reviewer_id: int, listing_id: int, rating: int,
                  comment: str) -> int:
    comment = comment.strip()
    if not 1 <= int(rating) <= 5:
        raise ValueError("Ratings must be between 1 and 5 stars.")
    if not 1 <= len(comment) <= 800:
        raise ValueError("Review comments must contain 1 to 800 characters.")
    if reviewer_id == seller_id:
        raise ValueError("You cannot review your own seller profile.")
    with _connection(db_path) as conn:
        listing = conn.execute(
            "SELECT seller_id,status,buyer_id,sale_confirmed_at FROM market_listings WHERE guild_id=? AND listing_id=?",
            (guild_id, listing_id),
        ).fetchone()
        if (listing is None or listing["seller_id"] != seller_id or listing["status"] != "sold"
                or listing["buyer_id"] != reviewer_id or not listing["sale_confirmed_at"]):
            raise ValueError("Reviews are only available to the buyer who confirmed that completed sale.")
        try:
            cursor = conn.execute(
                "INSERT INTO seller_reviews(guild_id,seller_id,reviewer_id,listing_id,rating,comment,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (guild_id, seller_id, reviewer_id, listing_id, int(rating), comment, _now()),
            )
        except sqlite3.IntegrityError:
            raise ValueError("You have already reviewed this completed listing.") from None
        review_id = int(cursor.lastrowid)
        _audit(conn, guild_id, reviewer_id, "seller_review_submitted", "review", review_id)
    return review_id


def get_seller_profile(db_path: str | Path, guild_id: int,
                       seller_id: int) -> dict[str, Any] | None:
    with _connection(db_path) as conn:
        row = conn.execute(
            "SELECT s.*,COUNT(DISTINCT CASE WHEN l.status='active' THEN l.listing_id END) AS active_listings,"
            "COUNT(DISTINCT CASE WHEN l.status='sold' THEN l.listing_id END) AS completed_listings,"
            "COUNT(DISTINCT r.review_id) AS review_count,AVG(r.rating) AS average_rating "
            "FROM seller_profiles s LEFT JOIN market_listings l "
            "ON l.guild_id=s.guild_id AND l.seller_id=s.seller_id "
            "LEFT JOIN seller_reviews r ON r.guild_id=s.guild_id AND r.seller_id=s.seller_id "
            "WHERE s.guild_id=? AND s.seller_id=? GROUP BY s.guild_id,s.seller_id",
            (guild_id, seller_id),
        ).fetchone()
    return dict(row) if row else None


def get_seller_reviews(db_path: str | Path, guild_id: int,
                       seller_id: int, limit: int = 5) -> list[dict[str, Any]]:
    with _connection(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM seller_reviews WHERE guild_id=? AND seller_id=? "
            "ORDER BY created_at DESC LIMIT ?",
            (guild_id, seller_id, max(1, min(limit, 10))),
        ).fetchall()
    return [dict(row) for row in rows]


def get_market_stats(db_path: str | Path, guild_id: int) -> dict[str, int]:
    with _connection(db_path) as conn:
        listing_rows = conn.execute(
            "SELECT status,COUNT(*) AS total FROM market_listings WHERE guild_id=? GROUP BY status",
            (guild_id,),
        ).fetchall()
        sellers = conn.execute(
            "SELECT COUNT(*) FROM seller_profiles WHERE guild_id=?", (guild_id,)
        ).fetchone()[0]
        verified = conn.execute(
            "SELECT COUNT(*) FROM seller_profiles WHERE guild_id=? AND status='verified'", (guild_id,)
        ).fetchone()[0]
        reports = conn.execute(
            "SELECT COUNT(*) FROM listing_reports WHERE guild_id=? AND status='pending'", (guild_id,)
        ).fetchone()[0]
        favorites = conn.execute(
            "SELECT COUNT(*) FROM listing_favorites WHERE guild_id=?", (guild_id,)
        ).fetchone()[0]
    result = {"active": 0, "pending_sale": 0, "sold": 0, "archived": 0, "expired": 0}
    for row in listing_rows:
        if row["status"] in result:
            result[row["status"]] = int(row["total"])
    result.update({"sellers": int(sellers), "verified_sellers": int(verified),
                   "pending_reports": int(reports), "favorites": int(favorites)})
    return result


def format_price(listing: dict[str, Any]) -> str:
    amount = int(listing.get("price_cents", 0)) / 100
    currency = str(listing.get("currency", "USD"))
    symbol = "$" if currency == "USD" else f"{currency} "
    return f"{symbol}{amount:,.2f}"


def clean_text(value: str) -> str:
    """Normalize whitespace before display without removing user-authored wording."""
    return re.sub(r"\s+", " ", str(value)).strip()
