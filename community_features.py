"""First-party community replacements for Market Central's former Discord bots.

The module intentionally keeps moderation, leveling, referrals, temporary voice,
self-roles, partner rotation and server-directory tools in the existing SQLite DB.
It does not manage or expose webhook tokens, process payments, or claim to post to
third-party discovery networks.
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
    "intro_channel_id",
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
        """)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(community_config)")}
        for column in ("onboarding_role_id", "intro_channel_id"):
            if column not in columns:
                conn.execute(f"ALTER TABLE community_config ADD COLUMN {column} INTEGER")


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

    async def on_message(message: discord.Message) -> None:
        if message.guild is None or message.author.bot or not isinstance(message.author, discord.Member):
            return
        content = (message.content or "").strip()
        if not content:
            return
        settings = get_config(db_path, message.guild.id)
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
        ]
        lines = [f"**{name}:** {state}" for name, state in checks]
        await interaction.response.send_message(
            embed=make_embed("Market Central feature status", "\n".join(lines), green),
            ephemeral=True,
        )


async def stop_community_features(client: discord.Client) -> None:
    """Stop the scheduled partner rotation cleanly during bot shutdown."""
    task = getattr(client, "_community_partner_task", None)
    if task is None or task.done():
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
