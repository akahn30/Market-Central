"""First-party community features for Market Central's Discord bot.

The module keeps community settings and records in SQLite. Virtual coins have no
cash value; external social feeds and music providers are intentionally not implied.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import discord
from discord import app_commands

log = logging.getLogger("market_central.community")
INVITE_RE = re.compile(r"^https://(?:discord\.gg/[A-Za-z0-9-]+|discord\.com/invite/[A-Za-z0-9-]+)$")
DAILY_CHECKIN_XP = 25
DAILY_STREAK_BONUS_XP = 5
DAILY_STREAK_BONUS_DAYS = 7
CONFIG_COLUMNS = {
    "levels_enabled", "levels_channel_id", "referral_channel_id", "voice_trigger_id",
    "voice_category_id", "voice_user_limit", "mod_log_channel_id", "automod_enabled",
    "partner_channel_id", "directory_channel_id", "directory_invite",
    "directory_description", "directory_last_bump", "onboarding_role_id",
    "intro_channel_id", "starboard_channel_id", "starboard_threshold",
    "birthday_channel_id",
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def xp_required_for_level(level: int) -> int:
    """Cumulative XP needed to reach a level; level zero always needs zero XP."""
    if level <= 0:
        return 0
    return sum(100 + (current * current * 25) for current in range(1, level + 1))


def level_for_xp(xp: int) -> int:
    if xp < 0:
        return 0
    level = 0
    while xp >= xp_required_for_level(level + 1):
        level += 1
    return level


def valid_discord_invite(value: str) -> bool:
    return bool(INVITE_RE.fullmatch((value or "").strip()))


@contextmanager
def connect_db(db_path: str | Path) -> Any:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def claim_daily_checkin(
    db_path: str | Path, guild_id: int, user_id: int, claimed_on: date | None = None,
) -> dict[str, int | bool]:
    today = (claimed_on or utc_now().date()).isoformat()
    yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    with connect_db(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        previous = conn.execute(
            "SELECT last_date,streak,total_checkins FROM community_daily_checkins "
            "WHERE guild_id=? AND user_id=?",
            (guild_id, user_id),
        ).fetchone()
        if previous and previous["last_date"] == today:
            xp_row = conn.execute(
                "SELECT xp FROM community_levels WHERE guild_id=? AND user_id=?",
                (guild_id, user_id),
            ).fetchone()
            return {
                "claimed": False,
                "streak": int(previous["streak"]),
                "xp_awarded": 0,
                "total_xp": int(xp_row["xp"]) if xp_row else 0,
            }

        streak = int(previous["streak"]) + 1 if previous and previous["last_date"] == yesterday else 1
        bonus_days = min(streak - 1, DAILY_STREAK_BONUS_DAYS)
        xp_awarded = DAILY_CHECKIN_XP + bonus_days * DAILY_STREAK_BONUS_XP
        conn.execute(
            "INSERT INTO community_daily_checkins(guild_id,user_id,last_date,streak,total_checkins) "
            "VALUES(?,?,?,?,1) ON CONFLICT(guild_id,user_id) DO UPDATE SET "
            "last_date=excluded.last_date,streak=excluded.streak,"
            "total_checkins=community_daily_checkins.total_checkins+1",
            (guild_id, user_id, today, streak),
        )
        conn.execute(
            "INSERT INTO community_levels(guild_id,user_id,xp) VALUES(?,?,?) "
            "ON CONFLICT(guild_id,user_id) DO UPDATE SET "
            "xp=community_levels.xp+excluded.xp",
            (guild_id, user_id, xp_awarded),
        )
        total_xp = conn.execute(
            "SELECT xp FROM community_levels WHERE guild_id=? AND user_id=?",
            (guild_id, user_id),
        ).fetchone()["xp"]
    return {
        "claimed": True,
        "streak": streak,
        "xp_awarded": xp_awarded,
        "total_xp": int(total_xp),
    }


def init_community_db(db_path: str | Path) -> None:
    with connect_db(db_path) as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS community_config(
                guild_id INTEGER PRIMARY KEY,
                levels_enabled INTEGER NOT NULL DEFAULT 0,
                levels_channel_id INTEGER,
                referral_channel_id INTEGER,
                voice_trigger_id INTEGER,
                voice_category_id INTEGER,
                voice_user_limit INTEGER NOT NULL DEFAULT 0,
                mod_log_channel_id INTEGER,
                automod_enabled INTEGER NOT NULL DEFAULT 0,
                partner_channel_id INTEGER,
                directory_channel_id INTEGER,
                directory_invite TEXT,
                directory_description TEXT,
                directory_last_bump TEXT,
                onboarding_role_id INTEGER,
                intro_channel_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS community_levels(
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                xp INTEGER NOT NULL DEFAULT 0,
                last_xp_at TEXT,
                PRIMARY KEY(guild_id,user_id)
            );
            CREATE TABLE IF NOT EXISTS community_daily_checkins(
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                last_date TEXT NOT NULL,
                streak INTEGER NOT NULL DEFAULT 1,
                total_checkins INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY(guild_id,user_id)
            );
            CREATE TABLE IF NOT EXISTS community_level_rewards(
                guild_id INTEGER NOT NULL,
                level INTEGER NOT NULL,
                role_id INTEGER NOT NULL,
                PRIMARY KEY(guild_id,level),
                UNIQUE(guild_id,role_id)
            );
            CREATE TABLE IF NOT EXISTS community_warnings(
                warning_id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                moderator_id INTEGER NOT NULL,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1
            );
            CREATE INDEX IF NOT EXISTS community_warnings_user_idx
                ON community_warnings(guild_id,user_id,active,warning_id);
            CREATE TABLE IF NOT EXISTS community_invites(
                invite_id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                inviter_id INTEGER,
                joined_id INTEGER NOT NULL,
                invite_code TEXT,
                joined_at TEXT NOT NULL,
                UNIQUE(guild_id,joined_id)
            );
            CREATE INDEX IF NOT EXISTS community_invites_inviter_idx
                ON community_invites(guild_id,inviter_id);
            CREATE TABLE IF NOT EXISTS community_temp_voice(
                guild_id INTEGER NOT NULL,
                channel_id INTEGER PRIMARY KEY,
                owner_id INTEGER NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS community_allowed_roles(
                guild_id INTEGER NOT NULL,
                role_id INTEGER NOT NULL,
                added_by INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY(guild_id,role_id)
            );
            CREATE TABLE IF NOT EXISTS community_automod(
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                content_hash TEXT NOT NULL,
                hit_count INTEGER NOT NULL,
                window_started REAL NOT NULL,
                PRIMARY KEY(guild_id,user_id,content_hash)
            );
            CREATE TABLE IF NOT EXISTS community_partners(
                partner_id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                invite TEXT NOT NULL,
                description TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                last_sent_at TEXT,
                UNIQUE(guild_id,name)
            );
            CREATE TABLE IF NOT EXISTS community_starboard(
                source_message_id INTEGER PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                starboard_message_id INTEGER NOT NULL,
                star_count INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS community_sticky(
                channel_id INTEGER PRIMARY KEY,
                guild_id INTEGER NOT NULL,
                content TEXT NOT NULL,
                message_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS community_auto_threads(
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY(guild_id,channel_id)
            );
            CREATE TABLE IF NOT EXISTS community_birthdays(
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                month INTEGER NOT NULL,
                day INTEGER NOT NULL,
                last_announced_year INTEGER,
                PRIMARY KEY(guild_id,user_id)
            );
            CREATE TABLE IF NOT EXISTS community_events(
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                creator_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                starts_at TEXT NOT NULL,
                reminder_sent INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS community_events_due_idx
                ON community_events(reminder_sent,starts_at);
            CREATE TABLE IF NOT EXISTS community_economy(
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                coins INTEGER NOT NULL DEFAULT 0,
                last_daily TEXT,
                PRIMARY KEY(guild_id,user_id)
            );
            CREATE TABLE IF NOT EXISTS community_templates(
                template_id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                kind TEXT NOT NULL,
                name TEXT NOT NULL,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                UNIQUE(guild_id,kind,name)
            );
        """)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(community_config)")}
        for column, definition in (
            ("onboarding_role_id", "INTEGER"),
            ("intro_channel_id", "INTEGER"),
            ("starboard_channel_id", "INTEGER"),
            ("starboard_threshold", "INTEGER NOT NULL DEFAULT 3"),
            ("birthday_channel_id", "INTEGER"),
        ):
            if column not in columns:
                conn.execute(f"ALTER TABLE community_config ADD COLUMN {column} {definition}")


def set_birthday(db_path: str | Path, guild_id: int, user_id: int,
                 month: int, day: int) -> None:
    date(2000, month, day)
    with connect_db(db_path) as conn:
        conn.execute(
            "INSERT INTO community_birthdays(guild_id,user_id,month,day,last_announced_year) "
            "VALUES(?,?,?,?,NULL) ON CONFLICT(guild_id,user_id) DO UPDATE SET "
            "month=excluded.month,day=excluded.day,last_announced_year=NULL",
            (guild_id, user_id, month, day),
        )


def clear_birthday(db_path: str | Path, guild_id: int, user_id: int) -> bool:
    with connect_db(db_path) as conn:
        cursor = conn.execute(
            "DELETE FROM community_birthdays WHERE guild_id=? AND user_id=?",
            (guild_id, user_id),
        )
        return cursor.rowcount > 0


def birthdays_due(db_path: str | Path, guild_id: int, on_date: date) -> list[int]:
    with connect_db(db_path) as conn:
        rows = conn.execute(
            "SELECT user_id FROM community_birthdays WHERE guild_id=? AND month=? AND day=? "
            "AND (last_announced_year IS NULL OR last_announced_year<>?)",
            (guild_id, on_date.month, on_date.day, on_date.year),
        ).fetchall()
    return [int(row["user_id"]) for row in rows]


def mark_birthday_announced(db_path: str | Path, guild_id: int, user_id: int,
                            year: int) -> None:
    with connect_db(db_path) as conn:
        conn.execute(
            "UPDATE community_birthdays SET last_announced_year=? WHERE guild_id=? AND user_id=?",
            (year, guild_id, user_id),
        )


def add_community_event(
    db_path: str | Path, guild_id: int, creator_id: int, channel_id: int,
    title: str, starts_at: datetime, now: datetime | None = None,
) -> int:
    if starts_at.tzinfo is None or starts_at.utcoffset() is None:
        raise ValueError("Event time must include a timezone.")
    current = now or utc_now()
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("Current time must include a timezone.")
    starts_utc = starts_at.astimezone(timezone.utc)
    if starts_utc <= current.astimezone(timezone.utc):
        raise ValueError("Event time must be in the future.")
    with connect_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO community_events(guild_id,creator_id,channel_id,title,starts_at) "
            "VALUES(?,?,?,?,?)",
            (guild_id, creator_id, channel_id, title[:100], starts_utc.isoformat()),
        )
        return int(cursor.lastrowid)


def list_community_events(
    db_path: str | Path, guild_id: int, now: datetime | None = None,
) -> list[dict[str, Any]]:
    current = now or utc_now()
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("Current time must include a timezone.")
    with connect_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM community_events WHERE guild_id=? AND starts_at>=? "
            "ORDER BY starts_at LIMIT 20",
            (guild_id, current.astimezone(timezone.utc).isoformat()),
        ).fetchall()
    return [dict(row) for row in rows]


def due_community_events(
    db_path: str | Path, now: datetime | None = None,
) -> list[dict[str, Any]]:
    current = now or utc_now()
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("Current time must include a timezone.")
    lower = (current.astimezone(timezone.utc) - timedelta(minutes=10)).isoformat()
    upper = (current.astimezone(timezone.utc) + timedelta(minutes=10)).isoformat()
    with connect_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM community_events WHERE reminder_sent=0 "
            "AND starts_at>=? AND starts_at<=? ORDER BY starts_at",
            (lower, upper),
        ).fetchall()
    return [dict(row) for row in rows]


def mark_event_reminder_sent(db_path: str | Path, event_id: int) -> None:
    with connect_db(db_path) as conn:
        conn.execute(
            "UPDATE community_events SET reminder_sent=1 WHERE event_id=?",
            (event_id,),
        )


def remove_community_event(db_path: str | Path, guild_id: int, event_id: int) -> bool:
    with connect_db(db_path) as conn:
        cursor = conn.execute(
            "DELETE FROM community_events WHERE guild_id=? AND event_id=?",
            (guild_id, event_id),
        )
        return cursor.rowcount > 0


def economy_balance(db_path: str | Path, guild_id: int, user_id: int) -> int:
    with connect_db(db_path) as conn:
        row = conn.execute(
            "SELECT coins FROM community_economy WHERE guild_id=? AND user_id=?",
            (guild_id, user_id),
        ).fetchone()
    return int(row["coins"]) if row else 0


def claim_economy_daily(
    db_path: str | Path, guild_id: int, user_id: int, claimed_on: date | None = None,
) -> dict[str, int | bool]:
    today = (claimed_on or utc_now().date()).isoformat()
    with connect_db(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT coins,last_daily FROM community_economy WHERE guild_id=? AND user_id=?",
            (guild_id, user_id),
        ).fetchone()
        if row and row["last_daily"] == today:
            return {"claimed": False, "coins": int(row["coins"]), "reward": 0}
        balance = int(row["coins"]) if row else 0
        balance += 100
        conn.execute(
            "INSERT INTO community_economy(guild_id,user_id,coins,last_daily) VALUES(?,?,?,?) "
            "ON CONFLICT(guild_id,user_id) DO UPDATE SET coins=excluded.coins,last_daily=excluded.last_daily",
            (guild_id, user_id, balance, today),
        )
    return {"claimed": True, "coins": balance, "reward": 100}


def play_coinflip(
    db_path: str | Path, guild_id: int, user_id: int, wager: int, choice: str, won: bool,
) -> dict[str, int | bool]:
    if not 1 <= wager <= 10_000:
        raise ValueError("Wager must be between 1 and 10,000 coins.")
    if choice not in {"heads", "tails"}:
        raise ValueError("Choose heads or tails.")
    with connect_db(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT coins FROM community_economy WHERE guild_id=? AND user_id=?",
            (guild_id, user_id),
        ).fetchone()
        balance = int(row["coins"]) if row else 0
        if balance < wager:
            raise ValueError("You don't have enough coins for that wager.")
        balance += wager if won else -wager
        conn.execute(
            "INSERT INTO community_economy(guild_id,user_id,coins) VALUES(?,?,?) "
            "ON CONFLICT(guild_id,user_id) DO UPDATE SET coins=excluded.coins",
            (guild_id, user_id, balance),
        )
    return {"won": won, "coins": balance}


def save_community_template(
    db_path: str | Path, guild_id: int, kind: str, name: str, title: str, body: str,
) -> None:
    if kind not in {"embed", "welcome", "rules"}:
        raise ValueError("Template type must be embed, welcome, or rules.")
    with connect_db(db_path) as conn:
        conn.execute(
            "INSERT INTO community_templates(guild_id,kind,name,title,body) VALUES(?,?,?,?,?) "
            "ON CONFLICT(guild_id,kind,name) DO UPDATE SET title=excluded.title,body=excluded.body",
            (guild_id, kind, name[:50], title[:256], body[:4000]),
        )


def get_community_template(
    db_path: str | Path, guild_id: int, name: str,
) -> dict[str, Any] | None:
    with connect_db(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM community_templates WHERE guild_id=? AND name=? COLLATE NOCASE "
            "ORDER BY template_id LIMIT 1",
            (guild_id, name),
        ).fetchone()
    return dict(row) if row else None


def list_community_templates(db_path: str | Path, guild_id: int) -> list[dict[str, Any]]:
    with connect_db(db_path) as conn:
        rows = conn.execute(
            "SELECT kind,name,title FROM community_templates WHERE guild_id=? "
            "ORDER BY kind,name LIMIT 25",
            (guild_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def set_sticky_message(
    db_path: str | Path, guild_id: int, channel_id: int, content: str,
) -> None:
    with connect_db(db_path) as conn:
        conn.execute(
            "INSERT INTO community_sticky(channel_id,guild_id,content) VALUES(?,?,?) "
            "ON CONFLICT(channel_id) DO UPDATE SET guild_id=excluded.guild_id,"
            "content=excluded.content,message_id=NULL",
            (channel_id, guild_id, content[:1800]),
        )


def remove_sticky_message(db_path: str | Path, guild_id: int, channel_id: int) -> int | None:
    with connect_db(db_path) as conn:
        row = conn.execute(
            "SELECT message_id FROM community_sticky WHERE guild_id=? AND channel_id=?",
            (guild_id, channel_id),
        ).fetchone()
        conn.execute(
            "DELETE FROM community_sticky WHERE guild_id=? AND channel_id=?",
            (guild_id, channel_id),
        )
    return int(row["message_id"]) if row and row["message_id"] else None


def get_config(db_path: str | Path, guild_id: int) -> dict[str, Any]:
    with connect_db(db_path) as conn:
        conn.execute("INSERT OR IGNORE INTO community_config(guild_id) VALUES(?)", (guild_id,))
        row = conn.execute("SELECT * FROM community_config WHERE guild_id=?", (guild_id,)).fetchone()
    return dict(row) if row else {"guild_id": guild_id}


def set_config(db_path: str | Path, guild_id: int, **values: Any) -> None:
    updates = {key: value for key, value in values.items() if key in CONFIG_COLUMNS}
    if not updates:
        return
    with connect_db(db_path) as conn:
        conn.execute("INSERT OR IGNORE INTO community_config(guild_id) VALUES(?)", (guild_id,))
        assignments = ", ".join(f"{key}=?" for key in updates)
        conn.execute(
            f"UPDATE community_config SET {assignments} WHERE guild_id=?",
            (*updates.values(), guild_id),
        )


def add_warning(db_path: str | Path, guild_id: int, user_id: int,
                moderator_id: int, reason: str) -> int:
    with connect_db(db_path) as conn:
        cursor = conn.execute(
            "INSERT INTO community_warnings(guild_id,user_id,moderator_id,reason,created_at) "
            "VALUES(?,?,?,?,?)",
            (guild_id, user_id, moderator_id, reason[:1000], utc_now().isoformat()),
        )
        return int(cursor.lastrowid)


def list_warnings(db_path: str | Path, guild_id: int, user_id: int) -> list[dict[str, Any]]:
    with connect_db(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM community_warnings WHERE guild_id=? AND user_id=? AND active=1 "
            "ORDER BY warning_id DESC LIMIT 25", (guild_id, user_id)
        ).fetchall()
    return [dict(row) for row in rows]


def clear_warnings(db_path: str | Path, guild_id: int, user_id: int) -> int:
    with connect_db(db_path) as conn:
        cursor = conn.execute(
            "UPDATE community_warnings SET active=0 WHERE guild_id=? AND user_id=? AND active=1",
            (guild_id, user_id),
        )
        return int(cursor.rowcount)


def member_can_moderate(member: discord.Member) -> bool:
    p = member.guild_permissions
    return p.administrator or p.moderate_members or p.kick_members or p.ban_members


def target_is_manageable(guild: discord.Guild, actor: discord.Member,
                         target: discord.Member) -> tuple[bool, str]:
    if target.id == guild.owner_id:
        return False, "The server owner cannot be moderated by the bot."
    if target.id == actor.id:
        return False, "You cannot moderate yourself."
    if guild.me is None or target.top_role >= guild.me.top_role:
        return False, "Market Central's highest role must be above the target's highest role."
    if actor.id != guild.owner_id and target.top_role >= actor.top_role:
        return False, "Your highest role must be above the target's highest role."
    return True, ""


def _log_channel(guild: discord.Guild, db_path: str | Path) -> discord.TextChannel | None:
    channel_id = get_config(db_path, guild.id).get("mod_log_channel_id")
    channel = guild.get_channel(channel_id or 0)
    return channel if isinstance(channel, discord.TextChannel) else None


async def send_mod_log(guild: discord.Guild, db_path: str | Path,
                       embed: discord.Embed) -> None:
    channel = _log_channel(guild, db_path)
    if channel:
        try:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            log.exception("Could not send moderation log for guild %s", guild.id)


def role_is_safe_for_self_assign(role: discord.Role, guild: discord.Guild) -> bool:
    p = role.permissions
    dangerous = (
        p.administrator or p.manage_guild or p.manage_roles or p.manage_channels
        or p.kick_members or p.ban_members or p.moderate_members or p.manage_webhooks
    )
    return (not role.is_default() and not role.managed and not dangerous
            and guild.me is not None and role < guild.me.top_role)


def register_community_features(
    client: discord.Client,
    tree: app_commands.CommandTree,
    db_path: str | Path,
    brand: str,
    make_embed: Any,
    green: discord.Color,
    purple: discord.Color,
    red: discord.Color,
) -> None:
    """Attach first-party community commands and gateway listeners to the bot."""
    init_community_db(db_path)
    invite_cache: dict[int, dict[str, int]] = {}

    class CommunityOnboardingView(discord.ui.View):
        def __init__(self) -> None:
            super().__init__(timeout=None)

        @discord.ui.button(
            label="Get started",
            style=discord.ButtonStyle.success,
            custom_id="marketcentral:community:onboarding",
        )
        async def get_started(
            self, interaction: discord.Interaction, button: discord.ui.Button,
        ) -> None:
            guild = interaction.guild
            if guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message(
                    "Use this button inside the server.", ephemeral=True,
                )
                return
            settings = get_config(db_path, guild.id)
            role = guild.get_role(settings.get("onboarding_role_id") or 0)
            if role is None or not role_is_safe_for_self_assign(role, guild):
                await interaction.response.send_message(
                    "The welcome role is unavailable. Please contact a server moderator.",
                    ephemeral=True,
                )
                return
            if role not in interaction.user.roles:
                try:
                    await interaction.user.add_roles(role, reason="Community onboarding")
                except discord.Forbidden:
                    await interaction.response.send_message(
                        "I can't add the welcome role yet. A moderator needs to move my role above it.",
                        ephemeral=True,
                    )
                    return
                except discord.HTTPException:
                    log.exception("Could not assign onboarding role in guild %s", guild.id)
                    await interaction.response.send_message(
                        "Discord couldn't assign your role. Please try again later.",
                        ephemeral=True,
                    )
                    return
            message = f"You're all set — welcome to **{guild.name}**!"
            intro_channel = guild.get_channel(settings.get("intro_channel_id") or 0)
            if isinstance(intro_channel, discord.TextChannel):
                message += f"\nSay hello in {intro_channel.mention} when you're ready."
            await interaction.response.send_message(message, ephemeral=True)

    client.add_view(CommunityOnboardingView())

    community = app_commands.Group(
        name="community", description="Configure a welcoming community experience.",
    )

    @community.command(name="setup", description="Post a welcome panel for new community members.")
    @app_commands.default_permissions(manage_guild=True)
    async def community_setup(
        interaction: discord.Interaction,
        member_role: discord.Role,
        intro_channel: discord.TextChannel | None = None,
    ) -> None:
        guild = interaction.guild
        if guild is None:
            await interaction.response.send_message(
                "Run this command inside a server.", ephemeral=True,
            )
            return
        if not role_is_safe_for_self_assign(member_role, guild):
            await interaction.response.send_message(
                "Choose a regular member role below Market Central's highest role. "
                "Managed or elevated roles can't be used.",
                ephemeral=True,
            )
            return
        target = interaction.channel
        if not isinstance(target, discord.TextChannel):
            await interaction.response.send_message(
                "Post the welcome panel from a text channel.", ephemeral=True,
            )
            return
        set_config(
            db_path, guild.id,
            onboarding_role_id=member_role.id,
            intro_channel_id=intro_channel.id if intro_channel else None,
        )
        card = make_embed(
            f"Welcome to {guild.name}",
            "Read the server rules, then select **Get started** to receive your member role.",
            purple,
        )
        if intro_channel:
            card.add_field(
                name="Meet the community",
                value=f"Introduce yourself in {intro_channel.mention} whenever you're ready.",
                inline=False,
            )
        card.set_footer(text=f"{brand} · Community onboarding")
        try:
            await target.send(
                embed=card,
                view=CommunityOnboardingView(),
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "I need permission to send messages and embeds in this channel.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            log.exception("Could not post onboarding panel in guild %s", guild.id)
            await interaction.response.send_message(
                "Discord couldn't post the welcome panel. Please try again later.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            "Welcome panel posted. New members can use it to receive the member role.",
            ephemeral=True,
        )

    @community.command(name="starboard", description="Configure the starboard channel and reaction threshold.")
    @app_commands.default_permissions(manage_guild=True)
    async def community_starboard(
        interaction: discord.Interaction,
        channel: discord.TextChannel,
        threshold: app_commands.Range[int, 1, 25] = 3,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        set_config(
            db_path, interaction.guild.id,
            starboard_channel_id=channel.id, starboard_threshold=int(threshold),
        )
        await interaction.response.send_message(
            f"⭐ Starboard entries will appear in {channel.mention} after {threshold} star reaction(s).",
            ephemeral=True,
        )

    @community.command(name="sticky-set", description="Keep a message at the bottom of a text channel.")
    @app_commands.default_permissions(manage_guild=True)
    async def community_sticky_set(
        interaction: discord.Interaction,
        channel: discord.TextChannel,
        message: app_commands.Range[str, 1, 1800],
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        set_sticky_message(db_path, interaction.guild.id, channel.id, str(message))
        await interaction.response.send_message(
            f"Sticky message saved for {channel.mention}. It will repost after the next member message.",
            ephemeral=True,
        )

    @community.command(name="sticky-remove", description="Remove a channel's sticky message.")
    @app_commands.default_permissions(manage_guild=True)
    async def community_sticky_remove(
        interaction: discord.Interaction, channel: discord.TextChannel,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        message_id = remove_sticky_message(db_path, interaction.guild.id, channel.id)
        if message_id:
            try:
                old_message = await channel.fetch_message(message_id)
                await old_message.delete()
            except discord.NotFound:
                pass
            except discord.HTTPException:
                log.exception("Could not remove sticky message in channel %s", channel.id)
        await interaction.response.send_message(
            f"Sticky message removed from {channel.mention}." if message_id
            else f"No sticky message was configured for {channel.mention}.",
            ephemeral=True,
        )

    @community.command(name="auto-thread", description="Enable or disable a discussion thread for each message.")
    @app_commands.default_permissions(manage_guild=True)
    async def community_auto_thread(
        interaction: discord.Interaction,
        channel: discord.TextChannel,
        enabled: bool,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        with connect_db(db_path) as conn:
            conn.execute(
                "INSERT INTO community_auto_threads(guild_id,channel_id,enabled) VALUES(?,?,?) "
                "ON CONFLICT(guild_id,channel_id) DO UPDATE SET enabled=excluded.enabled",
                (interaction.guild.id, channel.id, int(enabled)),
            )
        await interaction.response.send_message(
            f"Automatic threads are {'enabled' if enabled else 'disabled'} for {channel.mention}.",
            ephemeral=True,
        )

    tree.add_command(community)

    async def on_ready() -> None:
        # Invite snapshots are refreshed after every reconnect, without touching user data.
        for guild in client.guilds:
            try:
                invites = await guild.invites()
                invite_cache[guild.id] = {item.code: (item.uses or 0) for item in invites}
            except (discord.Forbidden, discord.HTTPException):
                log.warning("Invite tracking unavailable in guild %s; check Manage Server permission", guild.id)
        task = getattr(client, "_community_partner_task", None)
        if task is None or task.done():
            setattr(client, "_community_partner_task", asyncio.create_task(partner_rotation_loop()))
        reminder_task = getattr(client, "_community_reminder_task", None)
        if reminder_task is None or reminder_task.done():
            setattr(
                client, "_community_reminder_task",
                asyncio.create_task(community_reminder_loop()),
            )

    async def partner_rotation_loop() -> None:
        await client.wait_until_ready()
        while not client.is_closed():
            try:
                for guild in client.guilds:
                    settings = get_config(db_path, guild.id)
                    channel = guild.get_channel(settings.get("partner_channel_id") or 0)
                    if not isinstance(channel, discord.TextChannel):
                        continue
                    with connect_db(db_path) as conn:
                        partner = conn.execute(
                            "SELECT * FROM community_partners WHERE guild_id=? AND active=1 "
                            "ORDER BY COALESCE(last_sent_at,'') ASC, partner_id ASC LIMIT 1",
                            (guild.id,),
                        ).fetchone()
                    if not partner:
                        continue
                    card = make_embed(
                        f"🤝 Community partner: {partner['name']}",
                        f"{partner['description']}\n\n[Join their server]({partner['invite']})",
                        purple,
                    )
                    card.set_footer(text=f"{brand} · Partner spotlight")
                    try:
                        await channel.send(embed=card, allowed_mentions=discord.AllowedMentions.none())
                    except discord.HTTPException:
                        log.exception("Partner rotation send failed in guild %s", guild.id)
                        continue
                    with connect_db(db_path) as conn:
                        conn.execute(
                            "UPDATE community_partners SET last_sent_at=? WHERE partner_id=?",
                            (utc_now().isoformat(), partner["partner_id"]),
                        )
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Partner rotation cycle failed")
            await asyncio.sleep(3600)

    async def community_reminder_loop() -> None:
        await client.wait_until_ready()
        while not client.is_closed():
            try:
                today = utc_now().date()
                for guild in client.guilds:
                    settings = get_config(db_path, guild.id)
                    birthday_channel = guild.get_channel(settings.get("birthday_channel_id") or 0)
                    if isinstance(birthday_channel, discord.TextChannel):
                        for user_id in birthdays_due(db_path, guild.id, today):
                            member = guild.get_member(user_id)
                            if member is None:
                                continue
                            try:
                                await birthday_channel.send(
                                    f"🎂 Happy birthday, {member.mention}!",
                                    allowed_mentions=discord.AllowedMentions(users=[member]),
                                )
                            except discord.HTTPException:
                                log.exception("Birthday announcement failed in guild %s", guild.id)
                            else:
                                mark_birthday_announced(db_path, guild.id, user_id, today.year)

                for event in due_community_events(db_path):
                    guild = client.get_guild(int(event["guild_id"]))
                    channel = guild.get_channel(int(event["channel_id"])) if guild else None
                    if not isinstance(channel, discord.TextChannel):
                        continue
                    starts = datetime.fromisoformat(event["starts_at"])
                    timestamp = int(starts.timestamp())
                    try:
                        await channel.send(
                            f"⏰ **{event['title']}** starts <t:{timestamp}:R> "
                            f"(<t:{timestamp}:t>).",
                            allowed_mentions=discord.AllowedMentions.none(),
                        )
                    except discord.HTTPException:
                        log.exception("Community event reminder failed for event %s", event["event_id"])
                    else:
                        mark_event_reminder_sent(db_path, int(event["event_id"]))
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Community reminder cycle failed")
            await asyncio.sleep(60)

    async def on_message(message: discord.Message) -> None:
        if message.guild is None or message.author.bot or not isinstance(message.author, discord.Member):
            return
        content = (message.content or "").strip()
        if not content:
            return
        settings = get_config(db_path, message.guild.id)
        with connect_db(db_path) as conn:
            sticky = conn.execute(
                "SELECT content,message_id FROM community_sticky "
                "WHERE guild_id=? AND channel_id=?",
                (message.guild.id, message.channel.id),
            ).fetchone()
            auto_thread = conn.execute(
                "SELECT enabled FROM community_auto_threads "
                "WHERE guild_id=? AND channel_id=?",
                (message.guild.id, message.channel.id),
            ).fetchone()
        if sticky:
            if sticky["message_id"]:
                try:
                    previous = await message.channel.fetch_message(int(sticky["message_id"]))
                    await previous.delete()
                except discord.NotFound:
                    pass
                except discord.HTTPException:
                    log.exception("Could not refresh sticky message in channel %s", message.channel.id)
            try:
                posted = await message.channel.send(
                    sticky["content"], allowed_mentions=discord.AllowedMentions.none(),
                )
            except discord.HTTPException:
                log.exception("Could not post sticky message in channel %s", message.channel.id)
            else:
                with connect_db(db_path) as conn:
                    conn.execute(
                        "UPDATE community_sticky SET message_id=? WHERE guild_id=? AND channel_id=?",
                        (posted.id, message.guild.id, message.channel.id),
                    )
        if auto_thread and auto_thread["enabled"] and isinstance(message.channel, discord.TextChannel):
            try:
                await message.create_thread(
                    name=(message.content.strip() or "Discussion")[:100],
                    auto_archive_duration=1440,
                    reason="Automatic community discussion thread",
                )
            except discord.Forbidden:
                log.warning("Auto-thread lacks thread permissions in channel %s", message.channel.id)
            except discord.HTTPException:
                log.exception("Could not create auto-thread in channel %s", message.channel.id)
        # Flood guard is opt-in. It reacts only to repeated identical messages in a short window.
        if settings.get("automod_enabled") and len(content) >= 3:
            now = utc_now().timestamp()
            digest = hashlib.sha256(content.casefold().encode("utf-8", errors="replace")).hexdigest()
            with connect_db(db_path) as conn:
                row = conn.execute(
                    "SELECT hit_count,window_started FROM community_automod "
                    "WHERE guild_id=? AND user_id=? AND content_hash=?",
                    (message.guild.id, message.author.id, digest),
                ).fetchone()
                if row and now - float(row["window_started"]) <= 8:
                    count = int(row["hit_count"]) + 1
                    conn.execute(
                        "UPDATE community_automod SET hit_count=? WHERE guild_id=? AND user_id=? AND content_hash=?",
                        (count, message.guild.id, message.author.id, digest),
                    )
                else:
                    count = 1
                    conn.execute(
                        "INSERT INTO community_automod(guild_id,user_id,content_hash,hit_count,window_started) "
                        "VALUES(?,?,?,?,?) ON CONFLICT(guild_id,user_id,content_hash) DO UPDATE SET "
                        "hit_count=excluded.hit_count,window_started=excluded.window_started",
                        (message.guild.id, message.author.id, digest, count, now),
                    )
            if count >= 5:
                try:
                    await message.delete()
                    if (message.guild.me and message.guild.me.guild_permissions.moderate_members
                            and message.author.top_role < message.guild.me.top_role):
                        await message.author.timeout(timedelta(minutes=2), reason="Repeated-message flood guard")
                    warning_id = add_warning(
                        db_path, message.guild.id, message.author.id, client.user.id if client.user else 0,
                        "Automatic flood guard: repeated identical messages.",
                    )
                    card = make_embed(
                        "Automatic flood guard",
                        f"{message.author.mention} had repeated identical messages removed. "
                        f"A short timeout may have been applied. Warning #{warning_id}.",
                        red,
                    )
                    await send_mod_log(message.guild, db_path, card)
                except discord.Forbidden:
                    log.warning("Flood guard lacks permission in guild %s", message.guild.id)
                except discord.HTTPException:
                    log.exception("Flood guard action failed")
                return
        if not settings.get("levels_enabled"):
            return
        now_dt = utc_now()
        with connect_db(db_path) as conn:
            row = conn.execute(
                "SELECT xp,last_xp_at FROM community_levels WHERE guild_id=? AND user_id=?",
                (message.guild.id, message.author.id),
            ).fetchone()
            if row and row["last_xp_at"]:
                try:
                    last = datetime.fromisoformat(row["last_xp_at"])
                    if last.tzinfo is None:
                        last = last.replace(tzinfo=timezone.utc)
                    if (now_dt - last).total_seconds() < 60:
                        return
                except ValueError:
                    pass
            old_xp = int(row["xp"]) if row else 0
            new_xp = old_xp + random.randint(5, 15)
            conn.execute(
                "INSERT INTO community_levels(guild_id,user_id,xp,last_xp_at) VALUES(?,?,?,?) "
                "ON CONFLICT(guild_id,user_id) DO UPDATE SET xp=excluded.xp,last_xp_at=excluded.last_xp_at",
                (message.guild.id, message.author.id, new_xp, now_dt.isoformat()),
            )
        old_level = level_for_xp(old_xp)
        new_level = level_for_xp(new_xp)
        if new_level <= old_level:
            return
        with connect_db(db_path) as conn:
            reward = conn.execute(
                "SELECT role_id FROM community_level_rewards WHERE guild_id=? AND level<=? "
                "ORDER BY level DESC LIMIT 1", (message.guild.id, new_level)
            ).fetchone()
        reward_note = ""
        if reward:
            role = message.guild.get_role(int(reward["role_id"]))
            if role and role_is_safe_for_self_assign(role, message.guild):
                try:
                    await message.author.add_roles(role, reason=f"Reached level {new_level}")
                    reward_note = f" Reward unlocked: **{role.name}**."
                except discord.HTTPException:
                    log.exception("Could not assign level reward in guild %s", message.guild.id)
        target = message.guild.get_channel(settings.get("levels_channel_id") or 0)
        channel = target if isinstance(target, discord.TextChannel) else message.channel
        try:
            await channel.send(
                embed=make_embed(
                    "🎉 Level up!",
                    f"{message.author.mention} reached **level {new_level}**!{reward_note}",
                    green,
                ),
                allowed_mentions=discord.AllowedMentions(users=[message.author]),
            )
        except discord.HTTPException:
            log.exception("Level-up notification failed")

    def starboard_card(message: discord.Message, count: int) -> discord.Embed:
        card = make_embed(
            "⭐ Starboard",
            f"{message.content[:1500] or '*No text content*'}\n\n"
            f"[Jump to message]({message.jump_url})",
            purple,
        )
        card.set_author(name=str(message.author), icon_url=message.author.display_avatar.url)
        card.add_field(name="Channel", value=message.channel.mention, inline=True)
        card.add_field(name="Stars", value=str(count), inline=True)
        return card

    async def on_reaction_add(
        reaction: discord.Reaction, user: discord.User | discord.Member,
    ) -> None:
        message = reaction.message
        if (
            message.guild is None or user.bot
            or str(reaction.emoji) not in {"⭐", "🌟"} or message.author.bot
        ):
            return
        settings = get_config(db_path, message.guild.id)
        channel = message.guild.get_channel(settings.get("starboard_channel_id") or 0)
        threshold = max(1, min(25, int(settings.get("starboard_threshold") or 3)))
        if not isinstance(channel, discord.TextChannel) or reaction.count < threshold:
            return
        if channel.id == message.channel.id:
            return
        with connect_db(db_path) as conn:
            existing = conn.execute(
                "SELECT starboard_message_id FROM community_starboard WHERE source_message_id=?",
                (message.id,),
            ).fetchone()
        card = starboard_card(message, reaction.count)
        if existing:
            try:
                board_message = await channel.fetch_message(int(existing["starboard_message_id"]))
                await board_message.edit(embed=card)
            except discord.NotFound:
                with connect_db(db_path) as conn:
                    conn.execute(
                        "DELETE FROM community_starboard WHERE source_message_id=?",
                        (message.id,),
                    )
            except discord.HTTPException:
                log.exception("Could not update starboard entry for message %s", message.id)
            return
        try:
            board_message = await channel.send(
                embed=card, allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            log.exception("Could not post starboard entry for message %s", message.id)
            return
        with connect_db(db_path) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO community_starboard"
                "(source_message_id,guild_id,channel_id,starboard_message_id,star_count) "
                "VALUES(?,?,?,?,?)",
                (message.id, message.guild.id, message.channel.id, board_message.id, reaction.count),
            )

    async def on_reaction_remove(
        reaction: discord.Reaction, user: discord.User | discord.Member,
    ) -> None:
        message = reaction.message
        if (
            message.guild is None or user.bot
            or str(reaction.emoji) not in {"⭐", "🌟"} or message.author.bot
        ):
            return
        settings = get_config(db_path, message.guild.id)
        channel = message.guild.get_channel(settings.get("starboard_channel_id") or 0)
        if not isinstance(channel, discord.TextChannel):
            return
        with connect_db(db_path) as conn:
            existing = conn.execute(
                "SELECT starboard_message_id FROM community_starboard WHERE source_message_id=?",
                (message.id,),
            ).fetchone()
        if not existing:
            return
        threshold = max(1, min(25, int(settings.get("starboard_threshold") or 3)))
        try:
            board_message = await channel.fetch_message(int(existing["starboard_message_id"]))
            if reaction.count < threshold:
                await board_message.delete()
                with connect_db(db_path) as conn:
                    conn.execute(
                        "DELETE FROM community_starboard WHERE source_message_id=?",
                        (message.id,),
                    )
            else:
                await board_message.edit(embed=starboard_card(message, reaction.count))
                with connect_db(db_path) as conn:
                    conn.execute(
                        "UPDATE community_starboard SET star_count=? WHERE source_message_id=?",
                        (reaction.count, message.id),
                    )
        except discord.NotFound:
            with connect_db(db_path) as conn:
                conn.execute(
                    "DELETE FROM community_starboard WHERE source_message_id=?",
                    (message.id,),
                )
        except discord.HTTPException:
            log.exception("Could not update starboard entry for message %s", message.id)

    async def on_member_join(member: discord.Member) -> None:
        if member.bot:
            return
        # Invite attribution is best effort. Unknown or vanity joins are recorded as unknown.
        inviter_id = None
        invite_code = None
        try:
            before = invite_cache.get(member.guild.id, {})
            current = await member.guild.invites()
            for item in current:
                old_uses = before.get(item.code, 0)
                if (item.uses or 0) > old_uses:
                    inviter_id = item.inviter.id if item.inviter else None
                    invite_code = item.code
                    break
            invite_cache[member.guild.id] = {item.code: (item.uses or 0) for item in current}
        except (discord.Forbidden, discord.HTTPException):
            log.info("Could not attribute invite for new member %s", member.id)
        with connect_db(db_path) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO community_invites(guild_id,inviter_id,joined_id,invite_code,joined_at) "
                "VALUES(?,?,?,?,?)",
                (member.guild.id, inviter_id, member.id, invite_code, utc_now().isoformat()),
            )
        settings = get_config(db_path, member.guild.id)
        channel = member.guild.get_channel(settings.get("referral_channel_id") or 0)
        if isinstance(channel, discord.TextChannel):
            inviter_text = f" invited by <@{inviter_id}>" if inviter_id else " (invite source unknown)"
            try:
                await channel.send(
                    embed=make_embed(
                        "New member joined",
                        f"{member.mention}{inviter_text}. Welcome to **{member.guild.name}**!",
                        green,
                    ),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except discord.HTTPException:
                log.exception("Referral join notification failed")

    async def on_voice_state_update(
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        settings = get_config(db_path, member.guild.id)
        trigger_id = settings.get("voice_trigger_id")
        if after.channel and after.channel.id == trigger_id and before.channel != after.channel:
            category = member.guild.get_channel(settings.get("voice_category_id") or 0)
            if not isinstance(category, discord.CategoryChannel):
                category = after.channel.category
            overwrites: dict[Any, discord.PermissionOverwrite] = {
                member.guild.default_role: discord.PermissionOverwrite(view_channel=False, connect=False),
                member: discord.PermissionOverwrite(
                    view_channel=True, connect=True, speak=True, stream=True, manage_channels=True
                ),
            }
            if member.guild.me:
                overwrites[member.guild.me] = discord.PermissionOverwrite(
                    view_channel=True, connect=True, speak=True, manage_channels=True
                )
            try:
                room = await member.guild.create_voice_channel(
                    name=f"{member.display_name}'s room"[:100],
                    category=category,
                    user_limit=max(0, min(99, int(settings.get("voice_user_limit") or 0))),
                    overwrites=overwrites,
                    reason=f"Temporary voice room for {member}",
                )
                with connect_db(db_path) as conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO community_temp_voice(guild_id,channel_id,owner_id,created_at) "
                        "VALUES(?,?,?,?)",
                        (member.guild.id, room.id, member.id, utc_now().isoformat()),
                    )
                await member.move_to(room, reason="Created temporary voice room")
            except discord.HTTPException:
                log.exception("Temporary voice room creation failed in guild %s", member.guild.id)
        if before.channel:
            with connect_db(db_path) as conn:
                temp = conn.execute(
                    "SELECT channel_id FROM community_temp_voice WHERE guild_id=? AND channel_id=?",
                    (member.guild.id, before.channel.id),
                ).fetchone()
            channel = member.guild.get_channel(before.channel.id)
            if temp and isinstance(channel, discord.VoiceChannel) and len(channel.members) == 0:
                try:
                    await channel.delete(reason="Temporary voice room is empty")
                except discord.HTTPException:
                    log.exception("Could not delete empty temporary voice room")
                finally:
                    with connect_db(db_path) as conn:
                        conn.execute("DELETE FROM community_temp_voice WHERE channel_id=?", (before.channel.id,))

    # discord.Client uses event handlers rather than commands.Bot.add_listener.
    # Export callbacks so the application's @client.event handlers can dispatch to them.
    setattr(client, "_community_on_ready", on_ready)
    setattr(client, "_community_on_message", on_message)
    setattr(client, "_community_on_member_join", on_member_join)
    setattr(client, "_community_on_voice_state_update", on_voice_state_update)
    setattr(client, "_community_on_reaction_add", on_reaction_add)
    setattr(client, "_community_on_reaction_remove", on_reaction_remove)

    # Leveling commands
    levels = app_commands.Group(name="levels", description="XP, levels, leaderboards and level rewards.")

    @levels.command(name="setup", description="Enable XP and choose where level-up cards are posted.")
    @app_commands.default_permissions(manage_guild=True)
    async def levels_setup(interaction: discord.Interaction, channel: discord.TextChannel) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        set_config(db_path, interaction.guild.id, levels_enabled=1, levels_channel_id=channel.id)
        await interaction.response.send_message(f"XP and level announcements are enabled. Cards will post in {channel.mention}.", ephemeral=True)

    @levels.command(name="disable", description="Disable XP tracking and level-up messages.")
    @app_commands.default_permissions(manage_guild=True)
    async def levels_disable(interaction: discord.Interaction) -> None:
        if interaction.guild:
            set_config(db_path, interaction.guild.id, levels_enabled=0)
        await interaction.response.send_message("XP tracking is disabled. Existing XP is preserved.", ephemeral=True)

    @levels.command(name="profile", description="View a member's XP and level.")
    async def levels_profile(interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        target = member or interaction.user
        with connect_db(db_path) as conn:
            row = conn.execute(
                "SELECT xp FROM community_levels WHERE guild_id=? AND user_id=?",
                (interaction.guild.id, target.id),
            ).fetchone()
        xp = int(row["xp"]) if row else 0
        level = level_for_xp(xp)
        card = make_embed(
            f"🏅 {target.display_name}'s level",
            f"**Level:** {level}\n**Total XP:** {xp:,}\n"
            f"**Progress:** {xp - xp_required_for_level(level):,} / "
            f"{xp_required_for_level(level + 1) - xp_required_for_level(level):,} XP",
            purple,
        )
        card.set_thumbnail(url=target.display_avatar.url)
        await interaction.response.send_message(embed=card, ephemeral=True)

    @levels.command(name="leaderboard", description="Show the top XP earners.")
    async def levels_leaderboard(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        with connect_db(db_path) as conn:
            rows = conn.execute(
                "SELECT user_id,xp FROM community_levels WHERE guild_id=? ORDER BY xp DESC LIMIT 10",
                (interaction.guild.id,),
            ).fetchall()
        lines = []
        for index, row in enumerate(rows, start=1):
            member = interaction.guild.get_member(int(row["user_id"]))
            name = member.display_name if member else f"User {row['user_id']}"
            lines.append(f"**{index}.** {name} · Level {level_for_xp(int(row['xp']))} · {int(row['xp']):,} XP")
        await interaction.response.send_message(
            embed=make_embed("🏆 Level leaderboard", "\n".join(lines) or "No XP has been earned yet.", purple),
            ephemeral=True,
        )

    @levels.command(name="reward", description="Set a safe role reward for reaching a level.")
    @app_commands.default_permissions(manage_guild=True)
    async def levels_reward(interaction: discord.Interaction,
                            level: app_commands.Range[int, 1, 1000],
                            role: discord.Role) -> None:
        if interaction.guild is None or not role_is_safe_for_self_assign(role, interaction.guild):
            await interaction.response.send_message("Choose a non-managed, non-staff role below Market Central's role.", ephemeral=True)
            return
        with connect_db(db_path) as conn:
            conn.execute(
                "INSERT INTO community_level_rewards(guild_id,level,role_id) VALUES(?,?,?) "
                "ON CONFLICT(guild_id,level) DO UPDATE SET role_id=excluded.role_id",
                (interaction.guild.id, int(level), role.id),
            )
        await interaction.response.send_message(f"{role.mention} is now the reward for level {level}.", ephemeral=True)

    @levels.command(name="rewards", description="List configured level rewards.")
    async def levels_rewards(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        with connect_db(db_path) as conn:
            rows = conn.execute(
                "SELECT level,role_id FROM community_level_rewards WHERE guild_id=? ORDER BY level",
                (interaction.guild.id,),
            ).fetchall()
        lines = [f"Level **{row['level']}** · <@&{row['role_id']}>" for row in rows]
        await interaction.response.send_message(
            embed=make_embed("Level rewards", "\n".join(lines) or "No rewards configured.", purple),
            ephemeral=True,
        )

    tree.add_command(levels)

    @tree.command(name="daily", description="Check in for daily XP and keep your streak going.")
    async def daily_checkin(interaction: discord.Interaction) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        if not get_config(db_path, interaction.guild.id).get("levels_enabled"):
            await interaction.response.send_message(
                "Daily check-ins are unavailable until staff enables leveling with `/levels setup`.",
                ephemeral=True,
            )
            return

        result = claim_daily_checkin(db_path, interaction.guild.id, interaction.user.id)
        if not result["claimed"]:
            await interaction.response.send_message(
                f"You already checked in today. Your current streak is {result['streak']} day(s).",
                ephemeral=True,
            )
            return

        old_level = level_for_xp(int(result["total_xp"]) - int(result["xp_awarded"]))
        new_level = level_for_xp(int(result["total_xp"]))
        reward_note = ""
        if new_level > old_level:
            with connect_db(db_path) as conn:
                reward = conn.execute(
                    "SELECT role_id FROM community_level_rewards WHERE guild_id=? AND level<=? "
                    "ORDER BY level DESC LIMIT 1",
                    (interaction.guild.id, new_level),
                ).fetchone()
            role = interaction.guild.get_role(int(reward["role_id"])) if reward else None
            if role and role_is_safe_for_self_assign(role, interaction.guild):
                try:
                    await interaction.user.add_roles(role, reason=f"Reached level {new_level}")
                    reward_note = f" You unlocked the **{role.name}** role."
                except discord.HTTPException:
                    log.exception("Could not assign daily check-in level reward in guild %s",
                                  interaction.guild.id)

        await interaction.response.send_message(
            f"Daily check-in complete: **+{result['xp_awarded']} XP**. "
            f"Streak: **{result['streak']} day(s)**. "
            f"Total: **{result['total_xp']} XP**.{reward_note}",
            ephemeral=True,
        )

    # Add replacement moderation commands to the existing moderation group.
    moderation = tree.get_command("moderation")
    if not isinstance(moderation, app_commands.Group):
        moderation = app_commands.Group(name="moderation", description="Market Central moderation tools.")
        tree.add_command(moderation)

    @moderation.command(name="warn", description="Issue a recorded warning to a member.")
    @app_commands.default_permissions(moderate_members=True)
    async def moderation_warn(interaction: discord.Interaction, member: discord.Member,
                              reason: app_commands.Range[str, 1, 500]) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        ok, error = target_is_manageable(interaction.guild, interaction.user, member)
        if not ok:
            await interaction.response.send_message(error, ephemeral=True)
            return
        warning_id = add_warning(db_path, interaction.guild.id, member.id, interaction.user.id, reason)
        card = make_embed("Member warned", f"Member: {member.mention}\nModerator: {interaction.user.mention}\nReason: {reason}\nWarning: #{warning_id}", red)
        await send_mod_log(interaction.guild, db_path, card)
        await interaction.response.send_message(embed=card, ephemeral=True)

    @moderation.command(name="warnings", description="View active warnings for a member.")
    @app_commands.default_permissions(moderate_members=True)
    async def moderation_warnings(interaction: discord.Interaction, member: discord.Member) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        rows = list_warnings(db_path, interaction.guild.id, member.id)
        lines = [f"**#{row['warning_id']}** · {row['reason'][:220]} · <t:{int(datetime.fromisoformat(row['created_at']).timestamp())}:R>" for row in rows]
        await interaction.response.send_message(
            embed=make_embed(f"Warnings for {member.display_name}", "\n".join(lines) or "No active warnings.", red),
            ephemeral=True,
        )

    @moderation.command(name="clear-warnings", description="Clear a member's active warnings.")
    @app_commands.default_permissions(moderate_members=True)
    async def moderation_clear_warnings(interaction: discord.Interaction, member: discord.Member) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        count = clear_warnings(db_path, interaction.guild.id, member.id)
        await interaction.response.send_message(f"Cleared {count} active warning(s) for {member.mention}.", ephemeral=True)

    @moderation.command(name="kick", description="Kick a member from the server.")
    @app_commands.default_permissions(kick_members=True)
    async def moderation_kick(interaction: discord.Interaction, member: discord.Member,
                              reason: app_commands.Range[str, 1, 500] = "No reason provided") -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        if not interaction.user.guild_permissions.kick_members:
            await interaction.response.send_message("You need Kick Members permission.", ephemeral=True)
            return
        ok, error = target_is_manageable(interaction.guild, interaction.user, member)
        if not ok:
            await interaction.response.send_message(error, ephemeral=True)
            return
        try:
            await member.kick(reason=f"{interaction.user}: {reason}")
        except discord.Forbidden:
            await interaction.response.send_message("Market Central needs Kick Members permission and a higher role.", ephemeral=True)
            return
        card = make_embed("Member kicked", f"Member: {member} ({member.id})\nModerator: {interaction.user.mention}\nReason: {reason}", red)
        await send_mod_log(interaction.guild, db_path, card)
        await interaction.response.send_message(embed=card, ephemeral=True)

    @moderation.command(name="ban", description="Ban a member with an optional message deletion window.")
    @app_commands.default_permissions(ban_members=True)
    async def moderation_ban(interaction: discord.Interaction, member: discord.Member,
                              reason: app_commands.Range[str, 1, 500] = "No reason provided",
                              delete_message_days: app_commands.Range[int, 0, 7] = 0) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        if not interaction.user.guild_permissions.ban_members:
            await interaction.response.send_message("You need Ban Members permission.", ephemeral=True)
            return
        ok, error = target_is_manageable(interaction.guild, interaction.user, member)
        if not ok:
            await interaction.response.send_message(error, ephemeral=True)
            return
        try:
            await interaction.guild.ban(
                member, reason=f"{interaction.user}: {reason}",
                delete_message_seconds=int(delete_message_days) * 86400,
            )
        except discord.Forbidden:
            await interaction.response.send_message("Market Central needs Ban Members permission and a higher role.", ephemeral=True)
            return
        card = make_embed("Member banned", f"Member: {member} ({member.id})\nModerator: {interaction.user.mention}\nReason: {reason}", red)
        await send_mod_log(interaction.guild, db_path, card)
        await interaction.response.send_message(embed=card, ephemeral=True)

    @moderation.command(name="set-log", description="Choose the private moderation log channel.")
    @app_commands.default_permissions(manage_guild=True)
    async def moderation_set_log(interaction: discord.Interaction, channel: discord.TextChannel) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        set_config(db_path, interaction.guild.id, mod_log_channel_id=channel.id)
        await interaction.response.send_message(f"Moderation logs will be sent to {channel.mention}.", ephemeral=True)

    @moderation.command(name="automod", description="Enable or disable the repeated-message flood guard.")
    @app_commands.default_permissions(manage_guild=True)
    async def moderation_automod(interaction: discord.Interaction, enabled: bool) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        set_config(db_path, interaction.guild.id, automod_enabled=int(enabled))
        state = "enabled" if enabled else "disabled"
        await interaction.response.send_message(
            f"Repeated-message flood guard is **{state}**. When enabled, five identical messages in eight seconds trigger cleanup and a short timeout if permissions allow.",
            ephemeral=True,
        )

    # Referral and invite tracking (requires Server Members Intent + Manage Server).
    referrals = app_commands.Group(name="referrals", description="Invite attribution and referral leaderboards.")

    @referrals.command(name="setup", description="Choose where new-member referral notices are posted.")
    @app_commands.default_permissions(manage_guild=True)
    async def referrals_setup(interaction: discord.Interaction, channel: discord.TextChannel) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        set_config(db_path, interaction.guild.id, referral_channel_id=channel.id)
        await interaction.response.send_message(f"Referral notices will post in {channel.mention}.", ephemeral=True)

    @referrals.command(name="leaderboard", description="Show members who invited the most people.")
    async def referrals_leaderboard(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        with connect_db(db_path) as conn:
            rows = conn.execute(
                "SELECT inviter_id,COUNT(*) AS joins FROM community_invites "
                "WHERE guild_id=? AND inviter_id IS NOT NULL GROUP BY inviter_id "
                "ORDER BY joins DESC LIMIT 10", (interaction.guild.id,)
            ).fetchall()
        lines = []
        for index, row in enumerate(rows, 1):
            member = interaction.guild.get_member(int(row["inviter_id"]))
            lines.append(f"**{index}.** {member.display_name if member else row['inviter_id']} · {row['joins']} joins")
        await interaction.response.send_message(
            embed=make_embed("📨 Invite leaderboard", "\n".join(lines) or "No tracked invites yet.", purple),
            ephemeral=True,
        )

    @referrals.command(name="profile", description="Show how many members someone has invited.")
    async def referrals_profile(interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        target = member or interaction.user
        with connect_db(db_path) as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS joins FROM community_invites WHERE guild_id=? AND inviter_id=?",
                (interaction.guild.id, target.id),
            ).fetchone()
        count = int(row["joins"]) if row else 0
        await interaction.response.send_message(
            embed=make_embed("Invite profile", f"{target.mention} has **{count}** tracked invite(s).", purple),
            ephemeral=True,
        )

    tree.add_command(referrals)

    # Temporary voice rooms.
    voice = app_commands.Group(name="voice", description="Temporary private voice rooms.")

    @voice.command(name="setup", description="Choose the channel that creates temporary voice rooms.")
    @app_commands.default_permissions(manage_channels=True)
    async def voice_setup(interaction: discord.Interaction, trigger: discord.VoiceChannel,
                          category: discord.CategoryChannel | None = None,
                          user_limit: app_commands.Range[int, 0, 99] = 0) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        set_config(db_path, interaction.guild.id,
                   voice_trigger_id=trigger.id,
                   voice_category_id=(category or trigger.category).id if (category or trigger.category) else None,
                   voice_user_limit=int(user_limit))
        await interaction.response.send_message(
            f"Join {trigger.mention} to create a private temporary room. Empty rooms are deleted automatically.",
            ephemeral=True,
        )

    @voice.command(name="allow", description="Allow a member into your temporary room.")
    async def voice_allow(interaction: discord.Interaction, member: discord.Member) -> None:
        channel = interaction.user.voice.channel if isinstance(interaction.user, discord.Member) and interaction.user.voice else None
        if not isinstance(channel, discord.VoiceChannel):
            await interaction.response.send_message("Join your temporary room first.", ephemeral=True)
            return
        with connect_db(db_path) as conn:
            row = conn.execute("SELECT owner_id FROM community_temp_voice WHERE channel_id=?", (channel.id,)).fetchone()
        if not row or int(row["owner_id"]) != interaction.user.id:
            await interaction.response.send_message("Only the room owner can manage access.", ephemeral=True)
            return
        await channel.set_permissions(member, view_channel=True, connect=True, speak=True)
        await interaction.response.send_message(f"{member.mention} can now join your room.", ephemeral=True)

    @voice.command(name="deny", description="Remove a member's access to your temporary room.")
    async def voice_deny(interaction: discord.Interaction, member: discord.Member) -> None:
        channel = interaction.user.voice.channel if isinstance(interaction.user, discord.Member) and interaction.user.voice else None
        if not isinstance(channel, discord.VoiceChannel):
            await interaction.response.send_message("Join your temporary room first.", ephemeral=True)
            return
        with connect_db(db_path) as conn:
            row = conn.execute("SELECT owner_id FROM community_temp_voice WHERE channel_id=?", (channel.id,)).fetchone()
        if not row or int(row["owner_id"]) != interaction.user.id:
            await interaction.response.send_message("Only the room owner can manage access.", ephemeral=True)
            return
        await channel.set_permissions(member, overwrite=None)
        await interaction.response.send_message(f"{member.mention}'s room override was removed.", ephemeral=True)

    @voice.command(name="rename", description="Rename your temporary room.")
    async def voice_rename(interaction: discord.Interaction, name: app_commands.Range[str, 1, 90]) -> None:
        channel = interaction.user.voice.channel if isinstance(interaction.user, discord.Member) and interaction.user.voice else None
        if not isinstance(channel, discord.VoiceChannel):
            await interaction.response.send_message("Join your temporary room first.", ephemeral=True)
            return
        with connect_db(db_path) as conn:
            row = conn.execute("SELECT owner_id FROM community_temp_voice WHERE channel_id=?", (channel.id,)).fetchone()
        if not row or int(row["owner_id"]) != interaction.user.id:
            await interaction.response.send_message("Only the room owner can rename it.", ephemeral=True)
            return
        await channel.edit(name=str(name), reason="Temporary room owner renamed channel")
        await interaction.response.send_message("Your room was renamed.", ephemeral=True)

    @voice.command(name="limit", description="Change the user limit for your temporary room.")
    async def voice_limit(interaction: discord.Interaction, limit: app_commands.Range[int, 0, 99]) -> None:
        channel = interaction.user.voice.channel if isinstance(interaction.user, discord.Member) and interaction.user.voice else None
        if not isinstance(channel, discord.VoiceChannel):
            await interaction.response.send_message("Join your temporary room first.", ephemeral=True)
            return
        with connect_db(db_path) as conn:
            row = conn.execute("SELECT owner_id FROM community_temp_voice WHERE channel_id=?", (channel.id,)).fetchone()
        if not row or int(row["owner_id"]) != interaction.user.id:
            await interaction.response.send_message("Only the room owner can change its limit.", ephemeral=True)
            return
        await channel.edit(user_limit=int(limit), reason="Temporary room owner changed user limit")
        await interaction.response.send_message(f"Room limit set to {limit or 'unlimited'}.", ephemeral=True)

    tree.add_command(voice)

    # Self-assign roles: only roles explicitly approved by staff and without elevated permissions.
    roles = app_commands.Group(name="roles", description="Self-assignable community roles.")

    @roles.command(name="allow", description="Add a safe role to the self-assign menu.")
    @app_commands.default_permissions(manage_roles=True)
    async def roles_allow(interaction: discord.Interaction, role: discord.Role) -> None:
        if interaction.guild is None or not role_is_safe_for_self_assign(role, interaction.guild):
            await interaction.response.send_message("That role is managed, elevated, or not below Market Central's role.", ephemeral=True)
            return
        with connect_db(db_path) as conn:
            conn.execute(
                "INSERT OR IGNORE INTO community_allowed_roles(guild_id,role_id,added_by,created_at) VALUES(?,?,?,?)",
                (interaction.guild.id, role.id, interaction.user.id, utc_now().isoformat()),
            )
        await interaction.response.send_message(f"{role.mention} is now available in the self-assign menu.", ephemeral=True)

    @roles.command(name="remove", description="Remove a role from the self-assign menu.")
    @app_commands.default_permissions(manage_roles=True)
    async def roles_remove(interaction: discord.Interaction, role: discord.Role) -> None:
        if interaction.guild:
            with connect_db(db_path) as conn:
                conn.execute("DELETE FROM community_allowed_roles WHERE guild_id=? AND role_id=?",
                             (interaction.guild.id, role.id))
        await interaction.response.send_message(f"{role.name} was removed from the self-assign menu.", ephemeral=True)

    class SelfRoleSelect(discord.ui.Select):
        def __init__(self, guild: discord.Guild, safe_roles: list[discord.Role]) -> None:
            options = [
                discord.SelectOption(label=role.name[:100], value=str(role.id),
                                     description=f"Toggle {role.name}"[:100])
                for role in safe_roles[:25]
            ]
            super().__init__(
                placeholder="Select the roles you want to keep",
                min_values=0, max_values=len(options), options=options,
                custom_id="marketcentral:selfroles:select",
            )
            self.guild_id = guild.id

        async def callback(self, interaction: discord.Interaction) -> None:
            if interaction.guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("Use this menu inside the server.", ephemeral=True)
                return
            selected = {int(value) for value in self.values}
            with connect_db(db_path) as conn:
                rows = conn.execute(
                    "SELECT role_id FROM community_allowed_roles WHERE guild_id=?",
                    (interaction.guild.id,),
                ).fetchall()
            allowed_ids = {int(row["role_id"]) for row in rows}
            allowed = [interaction.guild.get_role(role_id) for role_id in allowed_ids]
            safe = [role for role in allowed if role and role_is_safe_for_self_assign(role, interaction.guild)]
            current = {role.id for role in interaction.user.roles if role.id in allowed_ids}
            add = [role for role in safe if role.id in selected - current]
            remove = [role for role in safe if role.id in current - selected]
            try:
                if remove:
                    await interaction.user.remove_roles(*remove, reason="Self-role menu update")
                if add:
                    await interaction.user.add_roles(*add, reason="Self-role menu update")
            except discord.Forbidden:
                await interaction.response.send_message("Market Central cannot manage one or more selected roles. Move its role above the self-assign roles.", ephemeral=True)
                return
            await interaction.response.send_message(
                f"Updated your roles: {len(add)} added, {len(remove)} removed. Re-select any roles you want to keep.",
                ephemeral=True,
            )

    class SelfRoleView(discord.ui.View):
        def __init__(self, guild: discord.Guild, safe_roles: list[discord.Role]) -> None:
            super().__init__(timeout=3600)
            self.add_item(SelfRoleSelect(guild, safe_roles))

    @roles.command(name="menu", description="Post the self-assign role menu in this channel.")
    @app_commands.default_permissions(manage_guild=True)
    async def roles_menu(interaction: discord.Interaction, channel: discord.TextChannel | None = None) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        with connect_db(db_path) as conn:
            rows = conn.execute(
                "SELECT role_id FROM community_allowed_roles WHERE guild_id=? ORDER BY role_id",
                (interaction.guild.id,),
            ).fetchall()
        safe = []
        for row in rows:
            role = interaction.guild.get_role(int(row["role_id"]))
            if role and role_is_safe_for_self_assign(role, interaction.guild):
                safe.append(role)
        if not safe:
            await interaction.response.send_message("No self-assignable roles are configured. Use /roles allow first.", ephemeral=True)
            return
        target = channel or interaction.channel
        if not isinstance(target, discord.TextChannel):
            await interaction.response.send_message("Choose a text channel for the menu.", ephemeral=True)
            return
        card = make_embed("Choose your community roles", "Select every role you want to keep. Your selection replaces your current self-assigned roles.", purple)
        await target.send(embed=card, view=SelfRoleView(interaction.guild, safe))
        await interaction.response.send_message(f"Self-assign role menu posted in {target.mention}.", ephemeral=True)

    tree.add_command(roles)

    # Partner rotation replaces the simple recurring ad-posting portion of Automator.
    partners = app_commands.Group(name="partners", description="Manage community partner spotlights.")

    @partners.command(name="setup", description="Choose the channel for rotating partner spotlights.")
    @app_commands.default_permissions(manage_guild=True)
    async def partners_setup(interaction: discord.Interaction, channel: discord.TextChannel) -> None:
        if interaction.guild:
            set_config(db_path, interaction.guild.id, partner_channel_id=channel.id)
        await interaction.response.send_message(f"Partner spotlights will rotate in {channel.mention} once per hour when partners are active.", ephemeral=True)

    @partners.command(name="add", description="Add or update a community partner.")
    @app_commands.default_permissions(manage_guild=True)
    async def partners_add(interaction: discord.Interaction,
                           name: app_commands.Range[str, 2, 80],
                           invite: app_commands.Range[str, 1, 120],
                           description: app_commands.Range[str, 1, 800]) -> None:
        if interaction.guild is None or not valid_discord_invite(invite):
            await interaction.response.send_message("Provide a valid Discord invite URL, such as https://discord.gg/example.", ephemeral=True)
            return
        with connect_db(db_path) as conn:
            conn.execute(
                "INSERT INTO community_partners(guild_id,name,invite,description) VALUES(?,?,?,?) "
                "ON CONFLICT(guild_id,name) DO UPDATE SET invite=excluded.invite,description=excluded.description,active=1",
                (interaction.guild.id, str(name), str(invite), str(description)),
            )
        await interaction.response.send_message(f"Partner **{name}** was saved.", ephemeral=True)

    @partners.command(name="remove", description="Remove a community partner from rotation.")
    @app_commands.default_permissions(manage_guild=True)
    async def partners_remove(interaction: discord.Interaction, name: app_commands.Range[str, 2, 80]) -> None:
        if interaction.guild:
            with connect_db(db_path) as conn:
                conn.execute("DELETE FROM community_partners WHERE guild_id=? AND name=?",
                             (interaction.guild.id, str(name)))
        await interaction.response.send_message(f"Partner **{name}** was removed.", ephemeral=True)

    @partners.command(name="list", description="List active community partners.")
    async def partners_list(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        with connect_db(db_path) as conn:
            rows = conn.execute(
                "SELECT name,invite,description FROM community_partners WHERE guild_id=? AND active=1 ORDER BY name",
                (interaction.guild.id,),
            ).fetchall()
        lines = [f"**{row['name']}** · [Invite]({row['invite']}) · {row['description'][:100]}" for row in rows]
        await interaction.response.send_message(embed=make_embed("Community partners", "\n".join(lines) or "No partners added.", purple), ephemeral=True)

    tree.add_command(partners)

    # First-party directory posting replaces in-server bumps, not third-party directory reach.
    directory = app_commands.Group(name="directory", description="Market Central's own server listing and bump tools.")

    @directory.command(name="setup", description="Choose the channel for your server listing.")
    @app_commands.default_permissions(manage_guild=True)
    async def directory_setup(interaction: discord.Interaction, channel: discord.TextChannel) -> None:
        if interaction.guild:
            set_config(db_path, interaction.guild.id, directory_channel_id=channel.id)
        await interaction.response.send_message(f"Server listing posts will go to {channel.mention}.", ephemeral=True)

    @directory.command(name="publish", description="Save and publish this server's listing.")
    @app_commands.default_permissions(manage_guild=True)
    async def directory_publish(interaction: discord.Interaction,
                                invite: app_commands.Range[str, 1, 120],
                                description: app_commands.Range[str, 1, 1000]) -> None:
        if interaction.guild is None or not valid_discord_invite(invite):
            await interaction.response.send_message("Provide a valid Discord invite URL.", ephemeral=True)
            return
        settings = get_config(db_path, interaction.guild.id)
        channel = interaction.guild.get_channel(settings.get("directory_channel_id") or 0)
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message("Run /directory setup first.", ephemeral=True)
            return
        set_config(db_path, interaction.guild.id, directory_invite=str(invite), directory_description=str(description))
        card = make_embed(f"🌐 {interaction.guild.name}", str(description), purple)
        card.add_field(name="Members", value=str(interaction.guild.member_count or "Unknown"), inline=True)
        card.add_field(name="Join", value=f"[Join {interaction.guild.name}]({invite})", inline=True)
        if interaction.guild.icon:
            card.set_thumbnail(url=interaction.guild.icon.url)
        await channel.send(embed=card, allowed_mentions=discord.AllowedMentions.none())
        await interaction.response.send_message(f"Your server listing was published in {channel.mention}.", ephemeral=True)

    @directory.command(name="bump", description="Refresh your Market Central server listing (six-hour cooldown).")
    async def directory_bump(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        settings = get_config(db_path, interaction.guild.id)
        channel = interaction.guild.get_channel(settings.get("directory_channel_id") or 0)
        if not isinstance(channel, discord.TextChannel) or not settings.get("directory_invite"):
            await interaction.response.send_message("Run /directory setup and /directory publish first.", ephemeral=True)
            return
        if settings.get("directory_last_bump"):
            try:
                last = datetime.fromisoformat(settings["directory_last_bump"])
                remaining = timedelta(hours=6) - (utc_now() - last)
                if remaining.total_seconds() > 0:
                    await interaction.response.send_message(
                        f"Your next bump is available in about {int(remaining.total_seconds() // 60)} minute(s).",
                        ephemeral=True,
                    )
                    return
            except ValueError:
                pass
        card = make_embed(f"🔔 {interaction.guild.name} is active", settings.get("directory_description") or "Join our community.", purple)
        card.add_field(name="Join", value=f"[Join our server]({settings['directory_invite']})", inline=True)
        card.add_field(name="Members", value=str(interaction.guild.member_count or "Unknown"), inline=True)
        await channel.send(embed=card, allowed_mentions=discord.AllowedMentions.none())
        set_config(db_path, interaction.guild.id, directory_last_bump=utc_now().isoformat())
        await interaction.response.send_message(f"Listing refreshed in {channel.mention}. This is an in-server listing, not a DISBOARD or Guilds.me network bump.", ephemeral=True)

    tree.add_command(directory)

    birthdays = app_commands.Group(name="birthdays", description="Opt-in birthday announcements.")

    @birthdays.command(name="setup", description="Choose where opted-in birthdays are announced.")
    @app_commands.default_permissions(manage_guild=True)
    async def birthdays_setup(
        interaction: discord.Interaction, channel: discord.TextChannel,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        set_config(db_path, interaction.guild.id, birthday_channel_id=channel.id)
        await interaction.response.send_message(
            f"Opted-in birthdays will be announced in {channel.mention}.",
            ephemeral=True,
        )

    @birthdays.command(name="set", description="Opt in with your month and day (MM-DD).")
    async def birthdays_set(interaction: discord.Interaction, month_day: str) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        try:
            month_text, day_text = month_day.split("-", maxsplit=1)
            month, day = int(month_text), int(day_text)
            date(2000, month, day)
        except (ValueError, TypeError):
            await interaction.response.send_message(
                "Enter a valid month and day in MM-DD format, such as 04-23.",
                ephemeral=True,
            )
            return
        set_birthday(db_path, interaction.guild.id, interaction.user.id, month, day)
        await interaction.response.send_message(
            f"Birthday saved as **{month:02d}-{day:02d}**. Use `/birthdays clear` to opt out.",
            ephemeral=True,
        )

    @birthdays.command(name="clear", description="Remove your saved birthday and opt out.")
    async def birthdays_clear(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        removed = clear_birthday(db_path, interaction.guild.id, interaction.user.id)
        await interaction.response.send_message(
            "Your birthday was removed." if removed else "You don't have a saved birthday.",
            ephemeral=True,
        )

    tree.add_command(birthdays)

    events = app_commands.Group(name="events", description="Create community events with reminders.")

    @events.command(name="add", description="Schedule a community event and a 10-minute reminder.")
    @app_commands.default_permissions(manage_guild=True)
    async def events_add(
        interaction: discord.Interaction,
        title: app_commands.Range[str, 1, 100],
        starts_at: app_commands.Range[str, 1, 40],
        channel: discord.TextChannel,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        try:
            parsed = datetime.fromisoformat(str(starts_at).strip().replace("Z", "+00:00"))
            event_id = add_community_event(
                db_path, interaction.guild.id, interaction.user.id, channel.id,
                str(title), parsed,
            )
        except ValueError as exc:
            await interaction.response.send_message(
                f"Event not saved: {exc} Use an ISO-8601 time with a timezone, "
                "for example `2026-12-20T18:30:00-05:00`.",
                ephemeral=True,
            )
            return
        timestamp = int(parsed.timestamp())
        await interaction.response.send_message(
            f"Event **#{event_id} {title}** is scheduled for <t:{timestamp}:F> in {channel.mention}. "
            "A reminder will post 10 minutes before it starts.",
            ephemeral=True,
        )

    @events.command(name="list", description="List upcoming community events.")
    async def events_list(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        rows = list_community_events(db_path, interaction.guild.id)
        lines = []
        for row in rows:
            timestamp = int(datetime.fromisoformat(row["starts_at"]).timestamp())
            channel = interaction.guild.get_channel(int(row["channel_id"]))
            where = channel.mention if isinstance(channel, discord.TextChannel) else "channel unavailable"
            lines.append(f"**#{row['event_id']} {row['title']}** · <t:{timestamp}:F> · {where}")
        await interaction.response.send_message(
            embed=make_embed("Community events", "\n".join(lines) or "No events scheduled.", purple),
            ephemeral=True,
        )

    @events.command(name="remove", description="Cancel a scheduled community event.")
    @app_commands.default_permissions(manage_guild=True)
    async def events_remove(
        interaction: discord.Interaction, event_id: app_commands.Range[int, 1, 2_147_483_647],
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        removed = remove_community_event(db_path, interaction.guild.id, int(event_id))
        await interaction.response.send_message(
            f"Event #{event_id} was cancelled." if removed else f"Event #{event_id} was not found.",
            ephemeral=True,
        )

    tree.add_command(events)

    economy = app_commands.Group(name="economy", description="A small, server-only virtual coin economy.")

    @economy.command(name="balance", description="Check your virtual coin balance.")
    async def economy_balance_command(
        interaction: discord.Interaction, member: discord.Member | None = None,
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        target = member or interaction.user
        balance = economy_balance(db_path, interaction.guild.id, target.id)
        await interaction.response.send_message(
            embed=make_embed("Coin balance", f"{target.mention} has **{balance:,}** coins.", purple),
            ephemeral=True,
        )

    @economy.command(name="daily", description="Claim 100 virtual coins once per UTC day.")
    async def economy_daily_command(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        result = claim_economy_daily(db_path, interaction.guild.id, interaction.user.id)
        if not result["claimed"]:
            await interaction.response.send_message(
                f"You already claimed today. Balance: **{result['coins']:,}** coins.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            f"You claimed **100** coins. Balance: **{result['coins']:,}**.",
            ephemeral=True,
        )

    @economy.command(name="coinflip", description="Wager virtual coins on a coin flip.")
    @app_commands.choices(choice=[
        app_commands.Choice(name="Heads", value="heads"),
        app_commands.Choice(name="Tails", value="tails"),
    ])
    async def economy_coinflip_command(
        interaction: discord.Interaction,
        wager: app_commands.Range[int, 1, 10_000],
        choice: app_commands.Choice[str],
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        choice_value = choice.value
        outcome = random.choice(("heads", "tails"))
        try:
            result = play_coinflip(
                db_path, interaction.guild.id, interaction.user.id, int(wager),
                choice_value, outcome == choice_value,
            )
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        message = f"The coin landed **{outcome}**. "
        message += "You won!" if result["won"] else "You lost."
        await interaction.response.send_message(
            f"{message} Balance: **{result['coins']:,}** coins.",
            ephemeral=True,
        )

    tree.add_command(economy)

    templates = app_commands.Group(name="templates", description="Save and post community message templates.")

    @templates.command(name="save", description="Create or update an embed, welcome, or rules template.")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.choices(kind=[
        app_commands.Choice(name="Embed", value="embed"),
        app_commands.Choice(name="Welcome message", value="welcome"),
        app_commands.Choice(name="Rules", value="rules"),
    ])
    async def templates_save(
        interaction: discord.Interaction,
        kind: app_commands.Choice[str],
        name: app_commands.Range[str, 1, 50],
        title: app_commands.Range[str, 1, 256],
        body: app_commands.Range[str, 1, 1800],
    ) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        save_community_template(
            db_path, interaction.guild.id, kind.value, str(name), str(title), str(body),
        )
        await interaction.response.send_message(
            f"Template **{name}** ({kind.name.lower()}) saved.",
            ephemeral=True,
        )

    @templates.command(name="list", description="List saved community templates.")
    async def templates_list(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        rows = list_community_templates(db_path, interaction.guild.id)
        lines = [f"**{row['name']}** · {row['kind']} · {row['title']}" for row in rows]
        await interaction.response.send_message(
            embed=make_embed("Community templates", "\n".join(lines) or "No templates saved.", purple),
            ephemeral=True,
        )

    @templates.command(name="post", description="Post a saved template in this text channel.")
    @app_commands.default_permissions(manage_guild=True)
    async def templates_post(interaction: discord.Interaction, name: str) -> None:
        if interaction.guild is None or not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                "Use this command in a server text channel.", ephemeral=True,
            )
            return
        template = get_community_template(db_path, interaction.guild.id, name)
        if template is None:
            await interaction.response.send_message(
                f"Template **{name}** was not found. Use `/templates list` to see saved templates.",
                ephemeral=True,
            )
            return
        body = str(template["body"]).replace("{server}", interaction.guild.name)
        body = body.replace("{mention}", interaction.user.mention)
        try:
            if template["kind"] == "welcome":
                await interaction.channel.send(
                    body, allowed_mentions=discord.AllowedMentions.none(),
                )
            else:
                card = make_embed(str(template["title"]), body, purple)
                card.set_footer(text=f"{brand} · {template['kind'].title()} template")
                await interaction.channel.send(
                    embed=card, allowed_mentions=discord.AllowedMentions.none(),
                )
        except discord.Forbidden:
            await interaction.response.send_message(
                "I need permission to send messages and embeds in this channel.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            log.exception("Could not post community template in channel %s", interaction.channel.id)
            await interaction.response.send_message(
                "Discord couldn't post the template. Check the channel and try again.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            f"Template **{template['name']}** posted in {interaction.channel.mention}.",
            ephemeral=True,
        )

    tree.add_command(templates)

    @tree.command(name="community-status", description="Show which Market Central replacement features are configured.")
    async def community_status(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside the server.", ephemeral=True)
            return
        settings = get_config(db_path, interaction.guild.id)
        with connect_db(db_path) as conn:
            partner_count = conn.execute(
                "SELECT COUNT(*) AS n FROM community_partners WHERE guild_id=? AND active=1",
                (interaction.guild.id,),
            ).fetchone()["n"]
            role_count = conn.execute(
                "SELECT COUNT(*) AS n FROM community_allowed_roles WHERE guild_id=?",
                (interaction.guild.id,),
            ).fetchone()["n"]
            sticky_count = conn.execute(
                "SELECT COUNT(*) AS n FROM community_sticky WHERE guild_id=?",
                (interaction.guild.id,),
            ).fetchone()["n"]
            thread_count = conn.execute(
                "SELECT COUNT(*) AS n FROM community_auto_threads "
                "WHERE guild_id=? AND enabled=1",
                (interaction.guild.id,),
            ).fetchone()["n"]
            event_count = conn.execute(
                "SELECT COUNT(*) AS n FROM community_events WHERE guild_id=?",
                (interaction.guild.id,),
            ).fetchone()["n"]
            template_count = conn.execute(
                "SELECT COUNT(*) AS n FROM community_templates WHERE guild_id=?",
                (interaction.guild.id,),
            ).fetchone()["n"]
        checks = [
            ("Welcome", "uses existing /welcome settings; Server Members Intent required for real joins"),
            ("Tickets", "uses existing /tickets setup and transcript system"),
            ("Leveling", "enabled" if settings.get("levels_enabled") else "not configured"),
            ("Invite tracking", "configured" if settings.get("referral_channel_id") else "not configured"),
            ("Temporary voice", "configured" if settings.get("voice_trigger_id") else "not configured"),
            ("Moderation logs", "configured" if settings.get("mod_log_channel_id") else "not configured"),
            ("Flood guard", "enabled" if settings.get("automod_enabled") else "disabled"),
            ("Self-assign roles", f"{role_count} safe role(s) approved"),
            ("Partner rotation", f"{partner_count} partner(s), " + ("channel configured" if settings.get("partner_channel_id") else "no channel")),
            ("Server directory", "configured" if settings.get("directory_channel_id") and settings.get("directory_invite") else "not configured"),
            ("Starboard", "configured" if settings.get("starboard_channel_id") else "not configured"),
            ("Sticky messages", f"{sticky_count} channel(s) configured"),
            ("Auto-threads", f"{thread_count} channel(s) enabled"),
            ("Birthdays", "configured" if settings.get("birthday_channel_id") else "not configured"),
            ("Event reminders", f"{event_count} event(s) scheduled"),
            ("Economy", "virtual coins available"),
            ("Templates", f"{template_count} saved"),
        ]
        lines = [f"**{name}:** {state}" for name, state in checks]
        await interaction.response.send_message(
            embed=make_embed("Market Central feature status", "\n".join(lines), green),
            ephemeral=True,
        )


async def stop_community_features(client: discord.Client) -> None:
    """Stop scheduled community tasks cleanly during bot shutdown."""
    for attribute in ("_community_partner_task", "_community_reminder_task"):
        task = getattr(client, attribute, None)
        if task is None or task.done():
            continue
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
