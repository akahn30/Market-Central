"""Market Central Discord community bot: tickets, welcomes and branded integrations."""
from __future__ import annotations

import io
import logging
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv

from audit_service import (
    get_audit_analytics,
    get_audit_channel,
    get_audit_settings,
    init_audit_schema,
    mark_weekly_summary_sent,
    record_audit_event,
    record_message_activity,
)
from community_features import register_community_features, stop_community_features
from marketplace import init_marketplace_db
from marketplace_discord import (
    register_marketplace_commands,
    start_marketplace_expiry_task,
    stop_marketplace_expiry_task,
)
from ticket_service import (
    add_ticket_category,
    claim_ticket,
    find_ticket_by_id,
    init_ticket_schema,
    list_ticket_categories,
    mark_ticket_closed,
    release_ticket,
    remove_ticket_category,
    save_ticket_transcript,
    set_ticket_rating,
    tickets_waiting_for_rating,
)
from web_panel import resolve_panel_binding, start_panel

load_dotenv()
BRAND = os.getenv("BRAND_NAME", "Market Central").strip() or "Market Central"
TOKEN = os.getenv("DISCORD_BOT_TOKEN", "").strip()
GUILD_ID = os.getenv("DISCORD_GUILD_ID", "").strip()
MEMBER_INTENT = os.getenv("ENABLE_MEMBER_INTENT", "false").lower() in {"1", "true", "yes", "on"}
MESSAGE_CONTENT_INTENT = os.getenv("ENABLE_MESSAGE_CONTENT_INTENT", "false").lower() in {"1", "true", "yes", "on"}
DB_PATH = Path(os.getenv("DATABASE_PATH", "data/market_central.sqlite3"))
PANEL_PASSWORD = os.getenv("PANEL_PASSWORD", "").strip()
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(),
                    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
log = logging.getLogger("market_central")
PURPLE = discord.Color.from_rgb(116, 92, 245)
GREEN = discord.Color.from_rgb(74, 190, 139)
RED = discord.Color.from_rgb(225, 78, 91)
DEFAULT_WELCOME = "Welcome {mention} to **{server}**! Check out the channels and introduce yourself."


@contextmanager
def db() -> Any:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with db() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS guild_config(
                guild_id INTEGER PRIMARY KEY, welcome_channel_id INTEGER, welcome_message TEXT,
                panel_channel_id INTEGER, panel_message_id INTEGER, ticket_category_id INTEGER,
                ticket_log_channel_id INTEGER, staff_role_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS tickets(
                ticket_id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL UNIQUE, opener_id INTEGER NOT NULL, subject TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL, closed_at TEXT
            );
            CREATE INDEX IF NOT EXISTS tickets_open_idx ON tickets(guild_id, opener_id, status);
        """)
        init_ticket_schema(conn)
        init_audit_schema(conn)
    init_marketplace_db(DB_PATH)


def get_config(guild_id: int) -> dict[str, Any]:
    with db() as conn:
        row = conn.execute("SELECT * FROM guild_config WHERE guild_id=?", (guild_id,)).fetchone()
    return dict(row) if row else {"guild_id": guild_id}


def save_config(guild_id: int, **values: Any) -> None:
    allowed = {"welcome_channel_id", "welcome_message", "panel_channel_id", "panel_message_id",
               "ticket_category_id", "ticket_log_channel_id", "staff_role_id"}
    values = {k: v for k, v in values.items() if k in allowed}
    if not values:
        return
    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO guild_config(guild_id) VALUES(?)", (guild_id,))
        sql = ", ".join(f"{key}=?" for key in values)
        conn.execute(f"UPDATE guild_config SET {sql} WHERE guild_id=?", (*values.values(), guild_id))


def find_ticket(channel_id: int) -> dict[str, Any] | None:
    with db() as conn:
        row = conn.execute("SELECT * FROM tickets WHERE channel_id=?", (channel_id,)).fetchone()
    return dict(row) if row else None


def find_open_ticket(guild_id: int, user_id: int) -> dict[str, Any] | None:
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM tickets WHERE guild_id=? AND opener_id=? AND status='open' ORDER BY ticket_id DESC LIMIT 1",
            (guild_id, user_id),
        ).fetchone()
    return dict(row) if row else None


def make_embed(title: str, description: str = "", color: discord.Color = PURPLE) -> discord.Embed:
    card = discord.Embed(title=title[:256], description=description, color=color)
    card.set_footer(text=BRAND)
    return card


def staff_can_manage(member: discord.Member, settings: dict[str, Any]) -> bool:
    role_id = settings.get("staff_role_id")
    return (member.guild_permissions.administrator or member.guild_permissions.manage_channels
            or bool(role_id and any(role.id == role_id for role in member.roles)))


class TicketPanelView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label="Open a ticket", style=discord.ButtonStyle.primary, emoji="🎫",
                       custom_id="marketcentral:ticket:open")
    async def open_ticket_button(self, interaction: discord.Interaction,
                                 button: discord.ui.Button[Any]) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this panel inside the server.", ephemeral=True)
        else:
            categories = list_ticket_categories(DB_PATH, interaction.guild.id)
            if categories:
                await interaction.response.send_message(
                    "Choose a category for your ticket.",
                    view=TicketCategoryView(categories[:25]),
                    ephemeral=True,
                )
            else:
                await interaction.response.send_modal(TicketModal())


class TicketCategorySelect(discord.ui.Select[Any]):
    def __init__(self, categories: list[str]) -> None:
        super().__init__(
            placeholder="Choose a support category",
            min_values=1,
            max_values=1,
            options=[discord.SelectOption(label=name[:100], value=name) for name in categories],
            custom_id="marketcentral:ticket:category",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(TicketModal(category=self.values[0]))


class TicketCategoryView(discord.ui.View):
    def __init__(self, categories: list[str]) -> None:
        super().__init__(timeout=300)
        self.add_item(TicketCategorySelect(categories))


class TicketCloseView(discord.ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(label="Close ticket", style=discord.ButtonStyle.danger, emoji="🔒",
                       custom_id="marketcentral:ticket:close")
    async def close_ticket_button(self, interaction: discord.Interaction,
                                  button: discord.ui.Button[Any]) -> None:
        await close_ticket(interaction)


class TicketModal(discord.ui.Modal, title="Open a support ticket"):
    def __init__(self, category: str = "General") -> None:
        super().__init__()
        self.category = category
        self.add_item(discord.ui.TextInput(
            label="What do you need help with?", max_length=100, placeholder="Short subject",
        ))
        self.add_item(discord.ui.TextInput(
            label="Details", style=discord.TextStyle.paragraph, max_length=1500,
            placeholder="Explain what you need help with.",
        ))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            channel = await create_ticket(
                interaction, str(self.children[0].value), str(self.children[1].value), self.category,
            )
        except RuntimeError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send(
                "I need Manage Channels, View Channel, Send Messages and Embed Links to create tickets.",
                ephemeral=True)
        except discord.HTTPException:
            log.exception("Ticket creation failed")
            await interaction.followup.send("Discord could not create the ticket. Try again.", ephemeral=True)
        else:
            await interaction.followup.send(f"Your private ticket is ready: {channel.mention}", ephemeral=True)


async def setup_ticket_channels(
    guild: discord.Guild,
    panel_channel: discord.TextChannel | None = None,
    log_channel: discord.TextChannel | None = None,
    staff_role: discord.Role | None = None,
) -> tuple[discord.TextChannel, discord.CategoryChannel, discord.TextChannel]:
    settings = get_config(guild.id)
    category = guild.get_channel(settings.get("ticket_category_id") or 0)
    if not isinstance(category, discord.CategoryChannel):
        category = discord.utils.get(guild.categories, name="SUPPORT")
    if not isinstance(category, discord.CategoryChannel):
        category_overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False)}
        if guild.me:
            category_overwrites[guild.me] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True,
                manage_channels=True, attach_files=True)
        if staff_role:
            category_overwrites[staff_role] = discord.PermissionOverwrite(
                view_channel=True, send_messages=True, read_message_history=True, attach_files=True)
        category = await guild.create_category("SUPPORT", overwrites=category_overwrites)

    if panel_channel is None:
        panel_channel = guild.get_channel(settings.get("panel_channel_id") or 0)
    if not isinstance(panel_channel, discord.TextChannel):
        panel_channel = discord.utils.get(guild.text_channels, name="open-a-ticket")
    if not isinstance(panel_channel, discord.TextChannel):
        panel_channel = await guild.create_text_channel(
            "open-a-ticket", topic=f"Open a private support ticket with {BRAND}.")

    if log_channel is None:
        log_channel = guild.get_channel(settings.get("ticket_log_channel_id") or 0)
    if not isinstance(log_channel, discord.TextChannel):
        log_channel = discord.utils.get(guild.text_channels, name="ticket-logs")
    if not isinstance(log_channel, discord.TextChannel):
        log_channel = await guild.create_text_channel(
            "ticket-logs", category=category, topic="Private ticket transcripts and closure logs.")

    # Ticket logs are private even when an existing channel is reused.
    effective_staff = staff_role
    if effective_staff is None and settings.get("staff_role_id"):
        effective_staff = guild.get_role(settings["staff_role_id"])
    log_overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False)}
    if guild.me:
        log_overwrites[guild.me] = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True, attach_files=True)
    if effective_staff:
        log_overwrites[effective_staff] = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True, attach_files=True)
        await category.set_permissions(
            effective_staff, view_channel=True, send_messages=True,
            read_message_history=True, attach_files=True)
    await log_channel.edit(category=category, overwrites=log_overwrites,
                           topic="Private ticket transcripts and closure logs.")

    save_config(guild.id, panel_channel_id=panel_channel.id, ticket_category_id=category.id,
                ticket_log_channel_id=log_channel.id,
                staff_role_id=effective_staff.id if effective_staff else None)
    panel = make_embed(
        f"{BRAND} Support",
        "Need help? Press **Open a ticket** below to create a private channel with the support team.\n\n"
        "Please open one ticket per issue and include enough detail for the team to help.")
    panel.add_field(name="Private", value="Only you and the support team can view your ticket.", inline=True)
    panel.add_field(name="Simple", value="Tell us what you need and follow up in your ticket.", inline=True)
    if client.user:
        panel.set_thumbnail(url=client.user.display_avatar.url)
    message_id = settings.get("panel_message_id")
    if message_id:
        try:
            old_message = await panel_channel.fetch_message(message_id)
            await old_message.edit(embed=panel, view=TicketPanelView())
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            message_id = None
    if not message_id:
        posted = await panel_channel.send(embed=panel, view=TicketPanelView())
        message_id = posted.id
    save_config(guild.id, panel_message_id=message_id)
    return panel_channel, category, log_channel


async def create_ticket(
    interaction: discord.Interaction, subject: str, details: str, category_name: str = "General",
) -> discord.TextChannel:
    guild, member = interaction.guild, interaction.user
    if guild is None or not isinstance(member, discord.Member):
        raise RuntimeError("Tickets must be opened inside the server.")
    categories = list_ticket_categories(DB_PATH, guild.id)
    if categories and category_name not in categories:
        raise RuntimeError("That ticket category is no longer available. Open a new ticket panel.")
    if not categories:
        category_name = "General"
    existing = find_open_ticket(guild.id, member.id)
    if existing:
        old = guild.get_channel(existing["channel_id"])
        if isinstance(old, discord.TextChannel):
            raise RuntimeError(f"You already have an open ticket: {old.mention}")
    settings = get_config(guild.id)
    category = guild.get_channel(settings.get("ticket_category_id") or 0)
    if not isinstance(category, discord.CategoryChannel):
        _, category, _ = await setup_ticket_channels(guild)
    overwrites: dict[Any, discord.PermissionOverwrite] = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        member: discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                            read_message_history=True, attach_files=True, embed_links=True),
    }
    if guild.me:
        overwrites[guild.me] = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True,
            manage_channels=True, attach_files=True, embed_links=True)
    staff_role = guild.get_role(settings["staff_role_id"]) if settings.get("staff_role_id") else None
    if staff_role:
        overwrites[staff_role] = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True, attach_files=True)
    slug = re.sub(r"[^a-z0-9-]+", "-", member.display_name.lower()).strip("-")[:20] or "member"
    channel = await guild.create_text_channel(
        f"ticket-{slug}", category=category, overwrites=overwrites,
        topic=f"Market Central ticket | opener_id={member.id}",
        reason=f"Support ticket opened by {member}")
    with db() as conn:
        conn.execute(
            "INSERT INTO tickets(guild_id,channel_id,opener_id,subject,created_at,category) "
            "VALUES(?,?,?,?,?,?)",
            (guild.id, channel.id, member.id, subject[:100],
             datetime.now(timezone.utc).isoformat(), category_name))
    content = f"{staff_role.mention} {member.mention}" if staff_role else member.mention
    card = make_embed(f"Ticket: {subject}", details, GREEN)
    card.add_field(name="Opened by", value=member.mention, inline=True)
    card.add_field(name="Category", value=category_name, inline=True)
    card.add_field(name="Close when resolved", value="Use the Close ticket button below.", inline=True)
    await channel.send(
        content=content, embed=card, view=TicketCloseView(),
        allowed_mentions=discord.AllowedMentions(users=[member], roles=[staff_role] if staff_role else []))
    return channel


async def close_ticket(interaction: discord.Interaction) -> None:
    channel, guild, user = interaction.channel, interaction.guild, interaction.user
    if not isinstance(channel, discord.TextChannel) or guild is None or not isinstance(user, discord.Member):
        await interaction.response.send_message("Use this inside a ticket channel.", ephemeral=True)
        return
    ticket = find_ticket(channel.id)
    if not ticket or ticket["status"] != "open":
        await interaction.response.send_message("This channel is not an open ticket.", ephemeral=True)
        return
    settings = get_config(guild.id)
    if user.id != ticket["opener_id"] and not staff_can_manage(user, settings):
        await interaction.response.send_message(
            "Only the ticket opener or support staff can close this ticket.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        transcript_sent = await close_ticket_channel(guild, channel, ticket, user)
    except ValueError as exc:
        await interaction.followup.send(str(exc), ephemeral=True)
        return
    except (sqlite3.Error, discord.HTTPException):
        log.exception("Ticket closure could not be completed")
        await interaction.followup.send(
            "The transcript could not be archived, so the ticket was not closed. Try again.",
            ephemeral=True,
        )
        return
    if interaction.message:
        try:
            await interaction.message.edit(view=None)
        except discord.HTTPException:
            pass
    status = ("Transcript saved and sent to the private staff log." if transcript_sent
              else "Transcript saved; it could not be sent to the staff log. Check bot access.")
    await interaction.followup.send(status, ephemeral=True)


async def close_ticket_channel(
    guild: discord.Guild,
    channel: discord.TextChannel,
    ticket: dict[str, Any],
    closed_by: discord.Member | None,
) -> bool:
    settings = get_config(guild.id)
    rows = []
    close_message = None
    async for message in channel.history(limit=500, oldest_first=True):
        if close_message is None and any(
            component.custom_id == "marketcentral:ticket:close"
            for row in message.components for component in row.children
        ):
            close_message = message
        body = message.clean_content
        if message.attachments:
            body += " " + " ".join(item.url for item in message.attachments)
        rows.append(f"[{message.created_at.strftime('%Y-%m-%d %H:%M UTC')}] "
                    f"{message.author} ({message.author.id}): {body}")
    transcript = "\n".join(rows) or "No messages recorded."
    save_ticket_transcript(DB_PATH, int(ticket["ticket_id"]), transcript)
    upload = discord.File(io.BytesIO(transcript.encode("utf-8", errors="replace")),
                          filename=f"ticket-{ticket['ticket_id']}-transcript.txt")
    logs = guild.get_channel(settings.get("ticket_log_channel_id") or 0)
    transcript_sent = False
    if isinstance(logs, discord.TextChannel):
        closed_by_text = closed_by.mention if closed_by else "Dashboard staff"
        log_card = make_embed(
            "Ticket closed",
            f"**Channel:** {channel.mention}\n**Opened by:** <@{ticket['opener_id']}>\n"
            f"**Closed by:** {closed_by_text}\n**Subject:** {ticket['subject']}", RED)
        try:
            await logs.send(embed=log_card, file=upload)
            transcript_sent = True
        except discord.HTTPException:
            log.exception("Ticket transcript upload failed")
    mark_ticket_closed(DB_PATH, int(guild.id), int(ticket["ticket_id"]),
                       closed_by.id if closed_by else None)
    if close_message:
        try:
            await close_message.edit(view=None)
        except discord.HTTPException:
            log.exception("Could not remove the closed ticket button")
    opener = guild.get_member(ticket["opener_id"])
    try:
        await channel.set_permissions(
            opener or discord.Object(id=int(ticket["opener_id"])),
            view_channel=True, send_messages=False, read_message_history=True, attach_files=False,
        )
    except discord.HTTPException:
        log.exception("Could not make the closed ticket read-only for its opener")
    try:
        await channel.edit(name=f"closed-{channel.name}"[:100],
                           topic=f"Closed ticket | opener_id={ticket['opener_id']}")
    except discord.HTTPException:
        log.exception("Could not rename closed ticket")
    try:
        rating_message = await channel.send(
            content=f"<@{ticket['opener_id']}> How was your support experience?",
            view=TicketRatingView(int(ticket["ticket_id"])),
            allowed_mentions=discord.AllowedMentions(users=[opener] if opener else []),
        )
        with db() as conn:
            conn.execute("UPDATE tickets SET rating_message_id=? WHERE ticket_id=?",
                         (rating_message.id, ticket["ticket_id"]))
    except discord.HTTPException:
        log.exception("Could not post ticket rating prompt")
    return transcript_sent


class TicketRatingButton(discord.ui.Button[Any]):
    def __init__(self, ticket_id: int, rating: int) -> None:
        super().__init__(
            label=f"{rating} ★",
            style=discord.ButtonStyle.secondary,
            custom_id=f"marketcentral:ticket:rate:{ticket_id}:{rating}",
        )
        self.ticket_id = ticket_id
        self.rating = rating

    async def callback(self, interaction: discord.Interaction) -> None:
        ticket = find_ticket_by_id(DB_PATH, int(interaction.guild_id or 0), self.ticket_id)
        if not ticket or interaction.user.id != ticket["opener_id"]:
            await interaction.response.send_message(
                "Only the person who opened this ticket can rate it.", ephemeral=True,
            )
            return
        if not set_ticket_rating(
            DB_PATH, int(interaction.guild_id or 0), self.ticket_id,
            interaction.user.id, self.rating,
        ):
            await interaction.response.send_message(
                "This ticket has already been rated.", ephemeral=True,
            )
            return
        await interaction.response.send_message("Thanks for rating your support experience.", ephemeral=True)
        if interaction.message:
            await interaction.message.edit(content=f"Support experience rated {self.rating}/5.", view=None)


class TicketRatingView(discord.ui.View):
    def __init__(self, ticket_id: int) -> None:
        super().__init__(timeout=None)
        for rating in range(1, 6):
            self.add_item(TicketRatingButton(ticket_id, rating))


class MarketCentralClient(discord.Client):
    async def setup_hook(self) -> None:
        init_db()
        if PANEL_PASSWORD:
            try:
                panel_host, panel_port = resolve_panel_binding()
            except ValueError as exc:
                raise SystemExit(str(exc)) from exc
            self._web_panel = start_panel(
                self, DB_PATH, PANEL_PASSWORD, panel_host, panel_port, MESSAGE_CONTENT_INTENT)
        else:
            self._web_panel = None
            log.warning("Web panel is disabled. Set a strong PANEL_PASSWORD to enable it.")
        if not self._weekly_audit_summaries.is_running():
            self._weekly_audit_summaries.start()
        if not self._management_schedule.is_running():
            self._management_schedule.start()
        await start_marketplace_expiry_task(self, DB_PATH, self._marketplace_update_listing)
        self.add_view(TicketPanelView())
        self.add_view(TicketCloseView())
        for ticket_id, message_id in tickets_waiting_for_rating(DB_PATH):
            self.add_view(TicketRatingView(ticket_id), message_id=message_id)
        try:
            if GUILD_ID:
                target = discord.Object(id=int(GUILD_ID))
                tree.copy_global_to(guild=target)
                synced = await tree.sync(guild=target)
                log.info("Synced %d commands to test server %s.", len(synced), GUILD_ID)
            else:
                synced = await tree.sync()
                log.info("Synced %d global commands.", len(synced))
        except (ValueError, discord.DiscordException):
            log.exception("Command sync failed")

    async def close(self) -> None:
        web_panel = getattr(self, "_web_panel", None)
        if web_panel is not None:
            web_panel.stop()
        if self._weekly_audit_summaries.is_running():
            self._weekly_audit_summaries.cancel()
        if self._management_schedule.is_running():
            self._management_schedule.cancel()
        await stop_marketplace_expiry_task(self)
        await stop_community_features(self)
        await super().close()

    async def on_ready(self) -> None:
        if self.user:
            log.info("Logged in as %s (%s).", self.user, self.user.id)
        community_handler = getattr(self, "_community_on_ready", None)
        if community_handler is not None:
            await community_handler()

    async def _send_weekly_audit_summaries(self) -> None:
        now = datetime.now(timezone.utc)
        if now.weekday() != 0 or now.hour < 9:
            return
        week = now.isocalendar()
        week_key = f"{week.year}-W{week.week:02d}"
        for guild in self.guilds:
            try:
                settings = get_audit_settings(DB_PATH, guild.id)
                channel_id = settings["weekly_channel_id"]
                if not channel_id or settings["last_summary_week"] == week_key:
                    continue
                channel = guild.get_channel(int(channel_id))
                if not isinstance(channel, discord.TextChannel):
                    continue
                analytics = get_audit_analytics(DB_PATH, guild.id, guild, now)
                month_activity = analytics["month_over_month"]
                busiest = analytics["busiest_hour"]
                busiest_text = f"{busiest:02d}:00 UTC" if busiest is not None else "No activity"
                summary = discord.Embed(
                    title="Your weekly community summary",
                    description=(
                        f"Activity last week: **{analytics['last_full_week']}** "
                        f"(week before: {analytics['week_before_last']})\n"
                        f"Activity this month: **{month_activity['current']}** "
                        f"(previous month: {month_activity['previous']})\n"
                        f"Busiest hour in the past 30 days: **{busiest_text}**"
                    ),
                    color=GREEN,
                    timestamp=now,
                )
                inviters = analytics["top_inviters"]
                if inviters:
                    summary.add_field(
                        name="Top inviters",
                        value="\n".join(
                            f"{item['name']}: {item['invites']}"
                            for item in inviters[:3]
                        ),
                        inline=False,
                    )
                await channel.send(
                    embed=summary, allowed_mentions=discord.AllowedMentions.none(),
                )
                mark_weekly_summary_sent(DB_PATH, guild.id, week_key)
            except (sqlite3.Error, discord.HTTPException, ValueError):
                log.exception("Could not send weekly analytics summary for guild %s", guild.id)

    @tasks.loop(seconds=30)
    async def _management_schedule(self) -> None:
        web_panel = getattr(self, "_web_panel", None)
        if web_panel is not None:
            await web_panel.run_due_scheduled_actions()

    @_management_schedule.before_loop
    async def _wait_for_management_schedule_ready(self) -> None:
        await self.wait_until_ready()

    @tasks.loop(hours=1)
    async def _weekly_audit_summaries(self) -> None:
        await self._send_weekly_audit_summaries()

    @_weekly_audit_summaries.before_loop
    async def _wait_for_audit_summary_ready(self) -> None:
        await self.wait_until_ready()

    async def manage_ticket(
        self, guild_id: int, ticket_id: int, action: str, payload: dict[str, str],
    ) -> None:
        guild = self.get_guild(guild_id)
        ticket = find_ticket_by_id(DB_PATH, guild_id, ticket_id)
        if guild is None or ticket is None:
            raise ValueError("That ticket is no longer available.")
        channel = guild.get_channel(int(ticket["channel_id"]))
        if not isinstance(channel, discord.TextChannel):
            raise ValueError("The ticket channel no longer exists.")
        if action == "claim":
            claim_ticket(DB_PATH, guild_id, ticket_id, None, "Dashboard staff")
            return
        if action == "release":
            release_ticket(DB_PATH, guild_id, ticket_id)
            return
        if action == "close":
            if ticket["status"] != "open":
                raise ValueError("This ticket is already closed.")
            await close_ticket_channel(guild, channel, ticket, None)
            return
        if action == "rename":
            if ticket["status"] != "open":
                raise ValueError("Only open tickets can be renamed.")
            await channel.edit(name=payload["name"], reason="Ticket renamed from dashboard")
            return
        if ticket["status"] != "open":
            raise ValueError("Only open tickets can be updated.")
        if action in {"add_member", "remove_member"}:
            member_id = int(payload["member_id"])
            member = guild.get_member(member_id)
            if member is None:
                try:
                    member = await guild.fetch_member(member_id)
                except discord.NotFound as exc:
                    raise ValueError("That member is not in this server.") from exc
            if action == "add_member":
                await channel.set_permissions(
                    member, view_channel=True, send_messages=True, read_message_history=True,
                    attach_files=True, reason="Added to ticket from dashboard",
                )
            else:
                await channel.set_permissions(
                    member, view_channel=False, send_messages=False, read_message_history=False,
                    reason="Removed from ticket from dashboard",
                )
            return
        if action == "reply":
            await channel.send(
                payload["content"], allowed_mentions=discord.AllowedMentions.none(),
            )
            return
        raise ValueError("That ticket action is not supported.")


intents = discord.Intents.default()
intents.members = MEMBER_INTENT
intents.message_content = MESSAGE_CONTENT_INTENT
client = MarketCentralClient(intents=intents)
tree = app_commands.CommandTree(client)
register_marketplace_commands(tree, client, DB_PATH, BRAND, make_embed, GREEN, PURPLE)


@tree.command(name="ping", description="Check whether Market Central is responding.")
async def ping(interaction: discord.Interaction) -> None:
    latency_ms = round(client.latency * 1000)
    await interaction.response.send_message(
        f"🏓 Pong! Market Central is responding. Gateway latency: {latency_ms} ms.",
        ephemeral=True,
    )


@tree.command(name="about", description="Show information about Market Central.")
async def about(interaction: discord.Interaction) -> None:
    card = make_embed(
        "Market Central",
        "Your community hub for support, welcome messages and branded server tools.",
    )
    if client.user:
        card.set_thumbnail(url=client.user.display_avatar.url)
    await interaction.response.send_message(embed=card, ephemeral=True)


@tree.command(name="setup", description="Set up welcome messages and private support tickets.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(staff_role="Optional role allowed to view private tickets and transcripts.")
async def server_setup(interaction: discord.Interaction, staff_role: discord.Role | None = None) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("Run this in a server.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    guild = interaction.guild
    try:
        welcome_channel = discord.utils.get(guild.text_channels, name="welcome")
        if welcome_channel is None:
            welcome_channel = await guild.create_text_channel(
                "welcome", topic=f"Welcome channel for {BRAND}.")
        save_config(guild.id, welcome_channel_id=welcome_channel.id, welcome_message=DEFAULT_WELCOME)
        panel, category, logs = await setup_ticket_channels(guild, staff_role=staff_role)
    except discord.Forbidden:
        await interaction.followup.send(
            "I need Manage Channels, View Channel, Send Messages, Embed Links, Attach Files and Read Message History.",
            ephemeral=True)
        return
    except discord.HTTPException:
        log.exception("Server setup failed for guild %s", guild.id)
        await interaction.followup.send(
            "Discord could not finish setup. Check the bot role permissions and retry.", ephemeral=True)
        return
    await interaction.followup.send(
        embed=make_embed(
            f"{BRAND} setup complete",
            f"Welcome: {welcome_channel.mention}\nTicket panel: {panel.mention}\n"
            f"Private support category: **{category.name}**\nTicket transcript logs: {logs.mention}\n\n"
            "Automatic join welcomes need Server Members Intent enabled in the Developer Portal.",
            GREEN),
        ephemeral=True)


welcome = app_commands.Group(name="welcome", description="Configure welcome messages.")


@welcome.command(name="setup", description="Choose the welcome channel and message.")
@app_commands.default_permissions(manage_guild=True)
@app_commands.describe(channel="Channel for welcome messages.",
                       message="Optional text. Placeholders: {mention}, {server}, {member_count}.")
async def welcome_setup(interaction: discord.Interaction, channel: discord.TextChannel,
                        message: str | None = None) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("Run this in a server.", ephemeral=True)
        return
    save_config(interaction.guild.id, welcome_channel_id=channel.id,
                welcome_message=(message or DEFAULT_WELCOME)[:1800])
    await interaction.response.send_message(
        f"Welcome messages are configured for {channel.mention}.", ephemeral=True)


@welcome.command(name="test", description="Send a welcome preview.")
@app_commands.default_permissions(manage_guild=True)
async def welcome_test(interaction: discord.Interaction) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("Run this in a server.", ephemeral=True)
        return
    settings = get_config(interaction.guild.id)
    channel = interaction.guild.get_channel(settings.get("welcome_channel_id") or 0)
    if not isinstance(channel, discord.TextChannel):
        await interaction.response.send_message("Run /setup or /welcome setup first.", ephemeral=True)
        return
    text = settings.get("welcome_message") or DEFAULT_WELCOME
    text = text.replace("{mention}", interaction.user.mention).replace("{server}", interaction.guild.name)
    text = text.replace("{member_count}", str(interaction.guild.member_count or ""))
    card = make_embed(f"Welcome to {interaction.guild.name}!", text)
    if isinstance(interaction.user, discord.Member):
        card.set_thumbnail(url=interaction.user.display_avatar.url)
    await channel.send(embed=card, allowed_mentions=discord.AllowedMentions.none())
    await interaction.response.send_message(f"Preview sent to {channel.mention}.", ephemeral=True)


@welcome.command(name="disable", description="Disable automatic welcome messages.")
@app_commands.default_permissions(manage_guild=True)
async def welcome_disable(interaction: discord.Interaction) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("Run this in a server.", ephemeral=True)
        return
    save_config(interaction.guild.id, welcome_channel_id=None)
    await interaction.response.send_message("Automatic welcome messages are disabled.", ephemeral=True)


tree.add_command(welcome)

tickets = app_commands.Group(name="tickets", description="Manage support tickets.")


@tickets.command(name="setup", description="Create or refresh the ticket panel.")
@app_commands.default_permissions(manage_channels=True)
@app_commands.describe(panel_channel="Optional public panel channel.",
                       log_channel="Optional private transcript channel.",
                       staff_role="Role with access to private tickets.")
async def tickets_setup(interaction: discord.Interaction,
                        panel_channel: discord.TextChannel | None = None,
                        log_channel: discord.TextChannel | None = None,
                        staff_role: discord.Role | None = None) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("Run this in a server.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        panel, category, logs = await setup_ticket_channels(
            interaction.guild, panel_channel, log_channel, staff_role)
    except discord.Forbidden:
        await interaction.followup.send(
            "I need Manage Channels, View Channel, Send Messages and Embed Links.", ephemeral=True)
        return
    except discord.HTTPException:
        log.exception("Ticket setup failed")
        await interaction.followup.send("Discord could not finish ticket setup.", ephemeral=True)
        return
    await interaction.followup.send(
        embed=make_embed("Tickets are ready",
                         f"Panel: {panel.mention}\nPrivate category: {category.name}\nLogs: {logs.mention}",
                         GREEN),
        ephemeral=True)


@tickets.command(name="close", description="Close the current support ticket.")
async def tickets_close(interaction: discord.Interaction) -> None:
    await close_ticket(interaction)


@tickets.command(name="category-add", description="Add a ticket category.")
@app_commands.default_permissions(manage_channels=True)
@app_commands.describe(name="Short category shown when members open a ticket.")
async def tickets_category_add(interaction: discord.Interaction, name: str) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("Run this in a server.", ephemeral=True)
        return
    try:
        add_ticket_category(DB_PATH, interaction.guild.id, name)
    except ValueError as exc:
        await interaction.response.send_message(str(exc), ephemeral=True)
        return
    await interaction.response.send_message(
        f"Ticket category **{name.strip()}** added.", ephemeral=True,
    )


@tickets.command(name="category-remove", description="Remove a ticket category.")
@app_commands.default_permissions(manage_channels=True)
@app_commands.describe(name="The category to remove.")
async def tickets_category_remove(interaction: discord.Interaction, name: str) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("Run this in a server.", ephemeral=True)
        return
    if not remove_ticket_category(DB_PATH, interaction.guild.id, name):
        await interaction.response.send_message("That ticket category does not exist.", ephemeral=True)
        return
    await interaction.response.send_message(
        f"Ticket category **{name.strip()}** removed. Existing tickets are unchanged.",
        ephemeral=True,
    )


@tickets.command(name="categories", description="List ticket categories.")
async def tickets_categories(interaction: discord.Interaction) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("Run this in a server.", ephemeral=True)
        return
    categories = list_ticket_categories(DB_PATH, interaction.guild.id)
    await interaction.response.send_message(
        "Configured categories: " + (", ".join(categories) if categories else "General (default)."),
        ephemeral=True,
    )


tree.add_command(tickets)

webhooks = app_commands.Group(name="webhooks", description="Create Market Central-branded webhooks.")


@webhooks.command(name="create", description="Create and test a branded webhook in a channel.")
@app_commands.default_permissions(manage_webhooks=True)
async def webhook_create(interaction: discord.Interaction, channel: discord.TextChannel) -> None:
    if interaction.guild is None:
        await interaction.response.send_message("Run this in a server.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        avatar = await client.user.display_avatar.read() if client.user else None
        hook = await channel.create_webhook(name=f"{BRAND} | Integrations", avatar=avatar)
        await hook.send(
            embed=make_embed("Webhook connected", f"This channel is connected to **{BRAND}**.", GREEN),
            username=BRAND,
            avatar_url=client.user.display_avatar.url if client.user else None,
            allowed_mentions=discord.AllowedMentions.none())
    except discord.Forbidden:
        await interaction.followup.send(
            "I need Manage Webhooks and permission to send messages in that channel.", ephemeral=True)
        return
    except discord.HTTPException:
        log.exception("Webhook creation or test failed")
        await interaction.followup.send("Discord could not create or test the webhook.", ephemeral=True)
        return
    await interaction.followup.send(
        embed=make_embed(
            "Branded webhook ready",
            f"Created and tested in {channel.mention}.\n\nWebhook URL:\n{hook.url}\n\n"
            "Keep this URL private. Anyone who has it can post to the channel. The bot does not store it.",
            GREEN),
        ephemeral=True)


tree.add_command(webhooks)


@tree.command(name="announce", description="Post a branded announcement embed.")
@app_commands.default_permissions(manage_guild=True)
async def announce(interaction: discord.Interaction, channel: discord.TextChannel,
                   title: app_commands.Range[str, 1, 200],
                   message: app_commands.Range[str, 1, 3500]) -> None:
    try:
        card = make_embed(str(title), str(message))
        card.timestamp = datetime.now(timezone.utc)
        await channel.send(embed=card, allowed_mentions=discord.AllowedMentions.none())
    except discord.Forbidden:
        await interaction.response.send_message(
            "I cannot post there. Check View Channel, Send Messages and Embed Links.", ephemeral=True)
        return
    except discord.HTTPException:
        log.exception("Announcement failed")
        await interaction.response.send_message("Discord could not post the announcement.", ephemeral=True)
        return
    await interaction.response.send_message(f"Announcement posted in {channel.mention}.", ephemeral=True)


moderation = app_commands.Group(name="moderation", description="Basic server moderation.")


@moderation.command(name="purge", description="Delete recent messages in this channel.")
@app_commands.default_permissions(manage_messages=True)
async def purge(interaction: discord.Interaction, amount: app_commands.Range[int, 1, 100]) -> None:
    if not isinstance(interaction.channel, discord.TextChannel):
        await interaction.response.send_message("Use this in a text channel.", ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        deleted = await interaction.channel.purge(
            limit=int(amount), check=lambda message: not message.pinned,
            reason=f"Cleanup by {interaction.user}")
    except discord.Forbidden:
        await interaction.followup.send(
            "I need Manage Messages and Read Message History.", ephemeral=True)
        return
    except discord.HTTPException:
        log.exception("Purge failed")
        await interaction.followup.send("Discord could not complete the cleanup.", ephemeral=True)
        return
    await interaction.followup.send(
        f"Removed {len(deleted)} message(s). Pinned messages were kept.", ephemeral=True)


@moderation.command(name="timeout", description="Temporarily timeout a server member.")
@app_commands.default_permissions(moderate_members=True)
async def timeout(interaction: discord.Interaction, member: discord.Member,
                  minutes: app_commands.Range[int, 1, 40320],
                  reason: app_commands.Range[str, 1, 400] = "No reason provided") -> None:
    actor = interaction.user
    if not isinstance(actor, discord.Member) or not actor.guild_permissions.moderate_members:
        await interaction.response.send_message("You need Moderate Members permission.", ephemeral=True)
        return
    if member.id == actor.id or (interaction.guild and member.id == interaction.guild.owner_id):
        await interaction.response.send_message(
            "You cannot timeout yourself or the server owner.", ephemeral=True)
        return
    if interaction.guild and interaction.guild.me and member.top_role >= interaction.guild.me.top_role:
        await interaction.response.send_message(
            "My highest role must be above the target member's highest role.", ephemeral=True)
        return
    try:
        await member.timeout(timedelta(minutes=int(minutes)), reason=str(reason))
    except discord.Forbidden:
        await interaction.response.send_message(
            "I need Moderate Members permission and a role above the target member.", ephemeral=True)
        return
    except discord.HTTPException:
        log.exception("Timeout failed")
        await interaction.response.send_message("Discord could not apply that timeout.", ephemeral=True)
        return
    await interaction.response.send_message(
        embed=make_embed("Member timed out",
                         f"Member: {member.mention}\nDuration: {minutes} minutes\nReason: {reason}", RED),
        ephemeral=True)


tree.add_command(moderation)

register_community_features(client, tree, DB_PATH, BRAND, make_embed, GREEN, PURPLE, RED)


@client.event
async def on_member_join(member: discord.Member) -> None:
    await write_audit_event(
        member.guild, "member_join", f"{member.mention} joined the server.",
        subject_id=member.id,
    )
    if MEMBER_INTENT:
        settings = get_config(member.guild.id)
        channel = member.guild.get_channel(settings.get("welcome_channel_id") or 0)
        if isinstance(channel, discord.TextChannel):
            text = settings.get("welcome_message") or DEFAULT_WELCOME
            text = text.replace("{mention}", member.mention).replace("{server}", member.guild.name)
            text = text.replace("{member_count}", str(member.guild.member_count or ""))
            card = make_embed(f"Welcome to {member.guild.name}!", text, GREEN)
            card.set_thumbnail(url=member.display_avatar.url)
            try:
                await channel.send(embed=card, allowed_mentions=discord.AllowedMentions(users=[member]))
            except discord.HTTPException:
                log.exception("Welcome message failed for member %s", member.id)
    web_panel = getattr(client, "_web_panel", None)
    if web_panel is not None:
        try:
            await web_panel.run_member_join_automations(member)
        except discord.HTTPException:
            log.exception("Member-join automation failed for member %s", member.id)
    community_handler = getattr(client, "_community_on_member_join", None)
    if community_handler is not None:
        await community_handler(member)


@client.event
async def on_member_remove(member: discord.Member) -> None:
    await write_audit_event(
        member.guild, "member_leave", f"{member} left the server.",
        subject_id=member.id,
    )


@client.event
async def on_member_update(before: discord.Member, after: discord.Member) -> None:
    before_roles = {role.id: role.name for role in before.roles}
    after_roles = {role.id: role.name for role in after.roles}
    added = [name for role_id, name in after_roles.items() if role_id not in before_roles]
    removed = [name for role_id, name in before_roles.items() if role_id not in after_roles]
    if added or removed:
        changes = []
        if added:
            changes.append(f"Added: {', '.join(added)}")
        if removed:
            changes.append(f"Removed: {', '.join(removed)}")
        await write_audit_event(
            after.guild, "role_change", f"Roles changed for {after.mention}. {'; '.join(changes)}",
            subject_id=after.id,
        )


@client.event
async def on_message(message: discord.Message) -> None:
    if message.guild is not None and not message.author.bot:
        try:
            record_message_activity(DB_PATH, message.guild.id, message.created_at)
        except sqlite3.Error:
            log.exception("Could not record message activity for guild %s", message.guild.id)
    web_panel = getattr(client, "_web_panel", None)
    if web_panel is not None:
        web_panel.capture_message(message)
    community_handler = getattr(client, "_community_on_message", None)
    if community_handler is not None:
        await community_handler(message)


@client.event
async def on_message_edit(before: discord.Message, after: discord.Message) -> None:
    if after.guild is None or after.author.bot:
        return
    before_attachments = tuple(attachment.id for attachment in before.attachments)
    after_attachments = tuple(attachment.id for attachment in after.attachments)
    if before.content == after.content and before_attachments == after_attachments:
        return
    before_text = before.content or "(content unavailable)"
    after_text = after.content or "(content unavailable)"
    change_details = (
        f"Before: {before_text[:700]}\nAfter: {after_text[:700]}"
        if before.content != after.content
        else f"Attachments changed from {len(before_attachments)} to {len(after_attachments)}."
    )
    await write_audit_event(
        after.guild,
        "message_edit",
        f"{after.author.mention} edited a message in {after.channel.mention}.\n"
        f"{change_details}",
        subject_id=after.author.id,
        channel_id=after.channel.id,
    )


@client.event
async def on_reaction_add(reaction: discord.Reaction, user: discord.User | discord.Member) -> None:
    community_handler = getattr(client, "_community_on_reaction_add", None)
    if community_handler is not None:
        await community_handler(reaction, user)


@client.event
async def on_reaction_remove(
    reaction: discord.Reaction, user: discord.User | discord.Member,
) -> None:
    community_handler = getattr(client, "_community_on_reaction_remove", None)
    if community_handler is not None:
        await community_handler(reaction, user)


@client.event
async def on_message_delete(message: discord.Message) -> None:
    if message.guild is None or message.author.bot:
        return
    content = message.content or "(content unavailable)"
    await write_audit_event(
        message.guild,
        "message_delete",
        f"{message.author.mention} deleted a message in {message.channel.mention}.\n"
        f"Content: {content[:1400]}\nAttachments: {len(message.attachments)}",
        subject_id=message.author.id,
        channel_id=message.channel.id,
    )


@client.event
async def on_member_ban(guild: discord.Guild, user: discord.User) -> None:
    await write_audit_event(
        guild, "ban", f"{user} was banned from the server.", subject_id=user.id,
    )


@client.event
async def on_member_unban(guild: discord.Guild, user: discord.User) -> None:
    await write_audit_event(
        guild, "ban", f"{user} was unbanned from the server.", subject_id=user.id,
    )


@client.event
async def on_voice_state_update(
    member: discord.Member,
    before: discord.VoiceState,
    after: discord.VoiceState,
) -> None:
    if before.channel != after.channel or (
        before.mute, before.deaf, before.self_mute, before.self_deaf
    ) != (
        after.mute, after.deaf, after.self_mute, after.self_deaf
    ):
        before_channel = before.channel.mention if before.channel else "not in voice"
        after_channel = after.channel.mention if after.channel else "not in voice"
        await write_audit_event(
            member.guild, "voice",
            f"{member.mention}: {before_channel} → {after_channel}.",
            subject_id=member.id,
            channel_id=after.channel.id if after.channel else (
                before.channel.id if before.channel else None
            ),
        )
    community_handler = getattr(client, "_community_on_voice_state_update", None)
    if community_handler is not None:
        await community_handler(member, before, after)


async def write_audit_event(
    guild: discord.Guild,
    event_type: str,
    detail: str,
    actor_id: int | None = None,
    subject_id: int | None = None,
    channel_id: int | None = None,
) -> None:
    try:
        record_audit_event(
            DB_PATH, guild.id, event_type, detail, actor_id, subject_id, channel_id,
        )
        target_id = get_audit_channel(DB_PATH, guild.id, event_type)
    except sqlite3.Error:
        log.exception("Could not save %s event for guild %s", event_type, guild.id)
        return
    if target_id is None:
        return
    target = guild.get_channel(target_id)
    if not isinstance(target, discord.TextChannel):
        return
    card = discord.Embed(
        title=f"Server log: {event_type.replace('_', ' ').title()}",
        description=detail[:4000],
        color=PURPLE,
        timestamp=discord.utils.utcnow(),
    )
    if subject_id is not None:
        card.add_field(name="Member ID", value=str(subject_id), inline=True)
    if actor_id is not None and actor_id != subject_id:
        card.add_field(name="Actor ID", value=str(actor_id), inline=True)
    try:
        await target.send(embed=card, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        log.exception("Could not send %s log to channel %s", event_type, target_id)


def main() -> None:
    if not TOKEN or TOKEN == "replace_with_your_bot_token":
        raise SystemExit("DISCORD_BOT_TOKEN is missing.")
    if GUILD_ID:
        try:
            int(GUILD_ID)
        except ValueError as exc:
            raise SystemExit("DISCORD_GUILD_ID must be numeric.") from exc
    if MEMBER_INTENT:
        log.info("Member join welcome listener enabled. Ensure Server Members Intent is enabled in the Developer Portal.")
    else:
        log.warning("Join welcomes and referral tracking need ENABLE_MEMBER_INTENT=true plus Server Members Intent in the Developer Portal.")
    if MESSAGE_CONTENT_INTENT:
        log.info("Message Content Intent enabled for leveling and repeated-message protection.")
    else:
        log.warning("Leveling and repeated-message protection need ENABLE_MESSAGE_CONTENT_INTENT=true plus Message Content Intent in the Developer Portal.")
    init_db()
    client.run(TOKEN, log_handler=None)


if __name__ == "__main__":
    main()
