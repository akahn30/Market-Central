"""Password-protected operations panel for the Market Central Discord bot."""
from __future__ import annotations

import asyncio
import csv
import hmac
import io
import json
import logging
import os
import secrets
import sqlite3
import threading
import time
from collections import deque
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import discord

from audit_service import (
    LOG_EVENT_TYPES,
    RETENTION_OPTIONS,
    get_audit_analytics,
    get_audit_export,
    get_audit_logs,
    get_audit_settings,
    save_audit_settings,
)
from ticket_service import (
    find_ticket_by_id,
    get_ticket_transcript,
    list_ticket_categories,
    list_tickets,
)

log = logging.getLogger("market_central.panel")
SESSION_COOKIE = "market_central_session"
SESSION_TTL_SECONDS = 12 * 60 * 60
MAX_REQUEST_BYTES = 16 * 1024
MAX_MESSAGES = 200


def resolve_panel_binding(environ: Mapping[str, str] | None = None) -> tuple[str, int]:
    settings = os.environ if environ is None else environ
    host = settings.get("PANEL_HOST", "").strip()
    if not host:
        host = "0.0.0.0" if settings.get("PORT") else "127.0.0.1"
    raw_port = settings.get("PORT") or settings.get("PANEL_PORT", "8080")
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise ValueError("PORT or PANEL_PORT must be a valid port number.") from exc
    if not 1 <= port <= 65535:
        raise ValueError("PORT or PANEL_PORT must be between 1 and 65535.")
    return host, port


@dataclass
class _Session:
    csrf_token: str
    expires_at: float


class WebPanel:
    def __init__(
        self,
        client: Any,
        db_path: str | Path,
        password: str,
        host: str = "127.0.0.1",
        port: int = 8080,
        message_content_enabled: bool = False,
    ) -> None:
        if not password:
            raise ValueError("A panel password is required.")
        if len(password) < 14:
            raise ValueError("PANEL_PASSWORD must contain at least 14 characters.")
        if len(password) > 256:
            raise ValueError("PANEL_PASSWORD must contain 256 characters or fewer.")
        self.client = client
        self.db_path = Path(db_path)
        self.password = password.encode("utf-8")
        self.host = host
        self.port = port
        self.message_content_enabled = message_content_enabled
        self._sessions: dict[str, _Session] = {}
        self._failed_logins: dict[str, deque[float]] = {}
        self._messages: deque[dict[str, Any]] = deque(maxlen=MAX_MESSAGES)
        self._lock = threading.RLock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._server is not None:
            return
        panel = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "MarketCentralPanel"
            sys_version = ""

            def setup(self) -> None:
                super().setup()
                self.connection.settimeout(10)

            def log_message(self, format: str, *args: Any) -> None:
                log.debug("Panel request from %s", self.client_address[0])

            def _headers(self, content_type: str, length: int) -> None:
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(length))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; script-src 'self'; style-src 'self'; "
                    "connect-src 'self'; img-src 'self' data:; object-src 'none'; "
                    "base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
                )

            def _json(
                self, status: int, value: Any, extra_headers: dict[str, str] | None = None
            ) -> None:
                body = json.dumps(value, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self._headers("application/json; charset=utf-8", len(body))
                for key, header_value in (extra_headers or {}).items():
                    self.send_header(key, header_value)
                self.end_headers()
                self.wfile.write(body)

            def _text(self, status: int, value: str, content_type: str) -> None:
                body = value.encode("utf-8")
                self.send_response(status)
                self._headers(content_type, len(body))
                self.end_headers()
                self.wfile.write(body)

            def _download(self, filename: str, value: str, content_type: str) -> None:
                body = value.encode("utf-8")
                self.send_response(200)
                self._headers(content_type, len(body))
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
                self.end_headers()
                self.wfile.write(body)

            def _read_json(self) -> dict[str, Any] | None:
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    return None
                if length < 1 or length > MAX_REQUEST_BYTES:
                    return None
                try:
                    value = json.loads(self.rfile.read(length))
                except (json.JSONDecodeError, UnicodeDecodeError):
                    return None
                return value if isinstance(value, dict) else None

            def _origin_is_same_host(self) -> bool:
                origin = self.headers.get("Origin")
                host = self.headers.get("Host")
                if not origin or not host:
                    return False
                parsed = urlsplit(origin)
                return (
                    parsed.scheme in {"http", "https"}
                    and parsed.netloc == host
                    and not parsed.path
                )

            def _is_secure_request(self) -> bool:
                if panel.host in {"127.0.0.1", "localhost", "::1"}:
                    return True
                forwarded_proto = self.headers.get("X-Forwarded-Proto", "").split(",")[0]
                return forwarded_proto.strip().lower() == "https"

            def _session_token(self) -> str | None:
                cookie = SimpleCookie()
                try:
                    cookie.load(self.headers.get("Cookie", ""))
                except CookieError:
                    return None
                morsel = cookie.get(SESSION_COOKIE)
                return morsel.value if morsel else None

            def _session(self) -> tuple[str, _Session] | None:
                token = self._session_token()
                if not token:
                    return None
                now = time.time()
                with panel._lock:
                    session = panel._sessions.get(token)
                    if session is None:
                        return None
                    if session.expires_at <= now:
                        panel._sessions.pop(token, None)
                        return None
                    return token, session

            def _authorized(self) -> tuple[str, _Session] | None:
                session = self._session()
                if session is None:
                    self._json(401, {"error": "Sign in to continue."})
                    return None
                return session

            def _require_write_auth(self) -> tuple[str, _Session] | None:
                if not self._origin_is_same_host():
                    self._json(403, {"error": "Request origin was rejected."})
                    return None
                session = self._authorized()
                if session is None:
                    return None
                if not hmac.compare_digest(
                    self.headers.get("X-CSRF-Token", "").encode("utf-8"),
                    session[1].csrf_token.encode("utf-8"),
                ):
                    self._json(403, {"error": "Request token is invalid."})
                    return None
                return session

            def do_GET(self) -> None:
                if not self._is_secure_request():
                    self._json(400, {"error": "Use the HTTPS endpoint for this panel."})
                    return
                path = urlsplit(self.path).path
                if path in {"/", "/panel"}:
                    self._text(200, (Path(__file__).parent / "docs" / "panel.html").read_text(
                        encoding="utf-8"), "text/html; charset=utf-8")
                elif path == "/assets/panel.css":
                    self._text(200, (Path(__file__).parent / "docs" / "panel.css").read_text(
                        encoding="utf-8"), "text/css; charset=utf-8")
                elif path == "/assets/panel.js":
                    self._text(200, (Path(__file__).parent / "docs" / "panel.js").read_text(
                        encoding="utf-8"), "text/javascript; charset=utf-8")
                elif path == "/api/session":
                    session = self._session()
                    if session is None:
                        self._json(401, {"authenticated": False})
                    else:
                        self._json(200, {"authenticated": True, "csrf": session[1].csrf_token})
                elif path == "/api/state":
                    if self._authorized() is None:
                        return
                    guild_id = parse_qs(urlsplit(self.path).query).get("guild_id", [None])[0]
                    try:
                        state = panel._state(guild_id)
                    except (sqlite3.Error, ValueError):
                        log.exception("Could not read panel state")
                        self._json(500, {"error": "Panel data could not be loaded."})
                    else:
                        self._json(200, state)
                elif path == "/api/messages":
                    if self._authorized() is None:
                        return
                    guild_id = parse_qs(urlsplit(self.path).query).get("guild_id", [None])[0]
                    with panel._lock:
                        messages = list(panel._messages)
                    if guild_id:
                        messages = [
                            message for message in messages if message["guild_id"] == guild_id
                        ]
                    self._json(200, {"messages": messages[-100:]})
                elif path == "/api/tickets":
                    if self._authorized() is None:
                        return
                    query = parse_qs(urlsplit(self.path).query)
                    guild_id = query.get("guild_id", [""])[0]
                    try:
                        tickets = panel._tickets_state(
                            guild_id,
                            query.get("status", ["open"])[0],
                            query.get("search", [""])[0],
                            query.get("category", [""])[0],
                        )
                    except (sqlite3.Error, ValueError):
                        log.exception("Could not read ticket dashboard")
                        self._json(500, {"error": "Tickets could not be loaded."})
                    else:
                        self._json(200, tickets)
                elif path == "/api/logging":
                    if self._authorized() is None:
                        return
                    guild_id = parse_qs(urlsplit(self.path).query).get("guild_id", [""])[0]
                    try:
                        state = panel._logging_state(guild_id)
                    except (sqlite3.Error, ValueError):
                        log.exception("Could not read event logs and analytics")
                        self._json(500, {"error": "Logs and analytics could not be loaded."})
                    else:
                        self._json(200, state)
                elif path == "/api/logs/export":
                    if self._authorized() is None:
                        return
                    guild_id = parse_qs(urlsplit(self.path).query).get("guild_id", [""])[0]
                    if not guild_id.isdecimal():
                        self._json(400, {"error": "Choose a valid server."})
                        return
                    if panel.client.get_guild(int(guild_id)) is None:
                        self._json(404, {"error": "That server is not available to the bot."})
                        return
                    try:
                        records = get_audit_export(panel.db_path, int(guild_id))
                    except sqlite3.Error:
                        log.exception("Could not export event logs")
                        self._json(500, {"error": "The event log export could not be prepared."})
                        return
                    output = io.StringIO(newline="")
                    writer = csv.DictWriter(output, fieldnames=[
                        "event_id", "event_type", "actor_id", "subject_id",
                        "channel_id", "detail", "created_at",
                    ])
                    writer.writeheader()
                    writer.writerows(records)
                    self._download(
                        f"market-central-logs-{guild_id}.csv",
                        output.getvalue(),
                        "text/csv; charset=utf-8",
                    )
                elif path == "/api/tickets/transcript":
                    if self._authorized() is None:
                        return
                    query = parse_qs(urlsplit(self.path).query)
                    guild_id = query.get("guild_id", [""])[0]
                    ticket_id = query.get("ticket_id", [""])[0]
                    if not guild_id.isdecimal() or not ticket_id.isdecimal():
                        self._json(400, {"error": "Choose a valid ticket."})
                        return
                    if panel.client.get_guild(int(guild_id)) is None:
                        self._json(404, {"error": "That server is not available to the bot."})
                        return
                    try:
                        ticket = find_ticket_by_id(
                            panel.db_path, int(guild_id), int(ticket_id),
                        )
                        transcript = (
                            get_ticket_transcript(panel.db_path, int(ticket_id)) if ticket else None
                        )
                    except sqlite3.Error:
                        log.exception("Could not read ticket transcript")
                        self._json(500, {"error": "The transcript could not be loaded."})
                        return
                    if transcript is None:
                        self._json(404, {"error": "No saved transcript is available."})
                    else:
                        self._json(200, {"ticket_id": int(ticket_id), "transcript": transcript})
                else:
                    self._json(404, {"error": "Not found."})

            def do_POST(self) -> None:
                if not self._is_secure_request():
                    self._json(400, {"error": "Use the HTTPS endpoint for this panel."})
                    return
                path = urlsplit(self.path).path
                if not self._origin_is_same_host():
                    self._json(403, {"error": "Request origin was rejected."})
                    return
                body = self._read_json()
                if body is None:
                    self._json(400, {"error": "A valid JSON request is required."})
                    return
                if path == "/api/login":
                    ip = self.client_address[0]
                    now = time.time()
                    with panel._lock:
                        for address, history in list(panel._failed_logins.items()):
                            while history and history[0] <= now - 600:
                                history.popleft()
                            if not history:
                                panel._failed_logins.pop(address, None)
                        attempts = panel._failed_logins.setdefault(ip, deque())
                        if len(attempts) >= 5:
                            self._json(
                                429,
                                {"error": "Too many sign-in attempts. Try again later."},
                                {"Retry-After": "600"},
                            )
                            return
                    supplied = body.get("password")
                    valid = isinstance(supplied, str) and hmac.compare_digest(
                        supplied.encode("utf-8"), panel.password)
                    if not valid:
                        with panel._lock:
                            attempts.append(now)
                        self._json(401, {"error": "That password was not accepted."})
                        return
                    token = secrets.token_urlsafe(32)
                    csrf = secrets.token_urlsafe(32)
                    with panel._lock:
                        for existing_token, existing in list(panel._sessions.items()):
                            if existing.expires_at <= now:
                                panel._sessions.pop(existing_token, None)
                        if len(panel._sessions) >= 100:
                            self._json(429, {"error": "Too many active panel sessions."})
                            return
                        panel._sessions[token] = _Session(csrf, now + SESSION_TTL_SECONDS)
                        panel._failed_logins.pop(ip, None)
                    secure = "" if panel.host in {"127.0.0.1", "localhost", "::1"} else "; Secure"
                    cookie = (f"{SESSION_COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; "
                              f"Max-Age={SESSION_TTL_SECONDS}{secure}")
                    self._json(200, {"authenticated": True, "csrf": csrf}, {"Set-Cookie": cookie})
                elif path == "/api/logout":
                    session = self._require_write_auth()
                    if session is None:
                        return
                    with panel._lock:
                        panel._sessions.pop(session[0], None)
                    secure = "" if panel.host in {"127.0.0.1", "localhost", "::1"} else "; Secure"
                    self._json(200, {"authenticated": False}, {
                        "Set-Cookie": (f"{SESSION_COOKIE}=; HttpOnly; SameSite=Strict; Path=/; "
                                       f"Max-Age=0{secure}")
                    })
                elif path == "/api/send":
                    session = self._require_write_auth()
                    if session is None:
                        return
                    channel_id = body.get("channel_id")
                    guild_id = body.get("guild_id")
                    content = body.get("content")
                    if (not isinstance(channel_id, str) or not channel_id.isdecimal()
                            or not isinstance(guild_id, str) or not guild_id.isdecimal()):
                        self._json(400, {"error": "Choose a valid text channel."})
                        return
                    if not isinstance(content, str) or not content.strip() or len(content) > 2000:
                        self._json(400, {"error": "Messages must contain 1 to 2,000 characters."})
                        return
                    future = asyncio.run_coroutine_threadsafe(
                        panel._send_message(int(guild_id), int(channel_id), content.strip()),
                        panel.client.loop)
                    try:
                        future.result(timeout=15)
                    except (TimeoutError, discord.HTTPException):
                        self._json(502, {"error": "Discord could not send that message."})
                    except ValueError as exc:
                        self._json(400, {"error": str(exc)})
                    else:
                        self._json(200, {"sent": True})
                elif path == "/api/announce":
                    session = self._require_write_auth()
                    if session is None:
                        return
                    channel_id = body.get("channel_id")
                    guild_id = body.get("guild_id")
                    title = body.get("title")
                    message = body.get("message")
                    if (not isinstance(channel_id, str) or not channel_id.isdecimal()
                            or not isinstance(guild_id, str) or not guild_id.isdecimal()):
                        self._json(400, {"error": "Choose a valid text channel."})
                        return
                    if not isinstance(title, str) or not 1 <= len(title.strip()) <= 200:
                        self._json(400, {"error": "Announcement titles must contain 1 to 200 characters."})
                        return
                    if not isinstance(message, str) or not 1 <= len(message.strip()) <= 3500:
                        self._json(400, {"error": "Announcements must contain 1 to 3,500 characters."})
                        return
                    future = asyncio.run_coroutine_threadsafe(
                        panel._send_announcement(
                            int(guild_id), int(channel_id), title.strip(), message.strip(),
                        ),
                        panel.client.loop)
                    try:
                        future.result(timeout=15)
                    except (TimeoutError, discord.HTTPException):
                        self._json(502, {"error": "Discord could not post that announcement."})
                    except ValueError as exc:
                        self._json(400, {"error": str(exc)})
                    else:
                        self._json(200, {"sent": True})
                elif path == "/api/tickets/action":
                    session = self._require_write_auth()
                    if session is None:
                        return
                    guild_id = body.get("guild_id")
                    ticket_id = body.get("ticket_id")
                    action = body.get("action")
                    if (not isinstance(guild_id, str) or not guild_id.isdecimal()
                            or not isinstance(ticket_id, str) or not ticket_id.isdecimal()):
                        self._json(400, {"error": "Choose a valid ticket."})
                        return
                    try:
                        payload = panel._validate_ticket_action(action, body)
                    except ValueError as exc:
                        self._json(400, {"error": str(exc)})
                        return
                    future = asyncio.run_coroutine_threadsafe(
                        panel._manage_ticket(
                            int(guild_id), int(ticket_id), str(action), payload,
                        ),
                        panel.client.loop)
                    try:
                        future.result(timeout=30)
                    except TimeoutError:
                        self._json(502, {"error": "The ticket action timed out."})
                    except (discord.HTTPException, ValueError) as exc:
                        self._json(400 if isinstance(exc, ValueError) else 502,
                                   {"error": str(exc) or "Discord could not update that ticket."})
                    except sqlite3.Error:
                        log.exception("Could not persist ticket action")
                        self._json(500, {"error": "The ticket update could not be saved."})
                    else:
                        self._json(200, {"updated": True})
                elif path == "/api/logging/config":
                    session = self._require_write_auth()
                    if session is None:
                        return
                    try:
                        guild_id, retention_days, channels, weekly_channel_id = (
                            panel._validate_audit_settings(body)
                        )
                        save_audit_settings(
                            panel.db_path, guild_id, retention_days, channels, weekly_channel_id,
                        )
                    except ValueError as exc:
                        self._json(400, {"error": str(exc)})
                    except sqlite3.Error:
                        log.exception("Could not save event log settings")
                        self._json(500, {"error": "The log settings could not be saved."})
                    else:
                        self._json(200, {"saved": True})
                else:
                    self._json(404, {"error": "Not found."})

        try:
            self._server = ThreadingHTTPServer((self.host, self.port), Handler)
        except OSError:
            log.exception("Could not start the web panel on %s:%d", self.host, self.port)
            raise
        self._server.daemon_threads = True
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="market-central-panel", daemon=True
        )
        self._thread.start()
        log.info("Web panel listening on %s:%d", self.host, self.port)
        if self.host not in {"127.0.0.1", "localhost", "::1"}:
            log.warning(
                "Panel is publicly bound; place it behind HTTPS and restrict network access."
            )

    def stop(self) -> None:
        with self._lock:
            self._messages.clear()
            self._sessions.clear()
            self._failed_logins.clear()
        if self._server is None:
            return
        self._server.shutdown()
        self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._server = None
        self._thread = None

    def capture_message(self, message: Any) -> None:
        if message.guild is None or message.author.bot:
            return
        text = message.content if self.message_content_enabled else ""
        if not text and not message.attachments:
            return
        record = {
            "guild_id": str(message.guild.id),
            "guild_name": message.guild.name,
            "channel_id": str(message.channel.id),
            "channel_name": getattr(message.channel, "name", "channel"),
            "author": getattr(message.author, "display_name", str(message.author)),
            "author_id": str(message.author.id),
            "content": text[:2000],
            "attachments": len(message.attachments),
            "created_at": message.created_at.isoformat(),
        }
        with self._lock:
            self._messages.append(record)

    def _state(self, guild_id: str | None) -> dict[str, Any]:
        guilds = list(self.client.guilds)
        selected = next((guild for guild in guilds if str(guild.id) == guild_id), None)
        if selected is None and guilds:
            selected = guilds[0]
        if selected is None:
            return {
                "connected": bool(self.client.is_ready()),
                "bot_name": str(self.client.user) if self.client.user else "Market Central",
                "latency_ms": (
                    round(self.client.latency * 1000) if self.client.is_ready() else None
                ),
                "guilds": [],
                "selected_guild_id": None,
                "channels": [],
                "stats": {"active_listings": 0, "open_tickets": 0},
                "engagement": {
                    "levels_enabled": False,
                    "total_xp": 0,
                    "xp_members": 0,
                    "daily_checkins_today": 0,
                    "leaderboard": [],
                    "level_rewards": [],
                    "self_roles": [],
                },
                "message_content_enabled": self.message_content_enabled,
            }
        with closing(sqlite3.connect(self.db_path, timeout=5)) as conn:
            active_listings = conn.execute(
                "SELECT COUNT(*) FROM market_listings WHERE guild_id=? AND status='active'",
                (selected.id,),
            ).fetchone()[0]
            open_tickets = conn.execute(
                "SELECT COUNT(*) FROM tickets WHERE guild_id=? AND status='open'",
                (selected.id,),
            ).fetchone()[0]
        channels = [
            {"id": str(channel.id), "name": channel.name, "category": channel.category.name
             if channel.category else ""}
            for channel in selected.text_channels
        ]
        return {
            "connected": bool(self.client.is_ready()),
            "bot_name": str(self.client.user) if self.client.user else "Market Central",
            "latency_ms": round(self.client.latency * 1000) if self.client.is_ready() else None,
            "guilds": [{"id": str(guild.id), "name": guild.name} for guild in guilds],
            "selected_guild_id": str(selected.id),
            "channels": channels,
            "stats": {"active_listings": active_listings, "open_tickets": open_tickets},
            "engagement": self._engagement_state(selected),
            "message_content_enabled": self.message_content_enabled,
        }

    def _logging_state(self, guild_id: str) -> dict[str, Any]:
        if not guild_id.isdecimal():
            return {"settings": None, "analytics": None, "logs": []}
        guild = self.client.get_guild(int(guild_id))
        if guild is None:
            raise ValueError("Choose a server available to the bot.")
        return {
            "settings": get_audit_settings(self.db_path, guild.id),
            "analytics": get_audit_analytics(self.db_path, guild.id, guild),
            "logs": get_audit_logs(self.db_path, guild.id),
        }

    def _validate_audit_settings(
        self, body: dict[str, Any],
    ) -> tuple[int, int, dict[str, int | None], int | None]:
        guild_id = body.get("guild_id")
        retention_days = body.get("retention_days")
        raw_channels = body.get("channels")
        weekly_channel = body.get("weekly_channel_id")
        if not isinstance(guild_id, str) or not guild_id.isdecimal():
            raise ValueError("Choose a valid server.")
        if type(retention_days) is not int or retention_days not in RETENTION_OPTIONS:
            raise ValueError("Choose a supported log retention period.")
        if not isinstance(raw_channels, dict) or set(raw_channels) != set(LOG_EVENT_TYPES):
            raise ValueError("Choose a log channel for each supported event type.")
        guild = self.client.get_guild(int(guild_id))
        if guild is None:
            raise ValueError("Choose a server available to the bot.")

        def validate_channel(value: Any) -> int | None:
            if value in ("", None):
                return None
            if not isinstance(value, str) or not value.isdecimal():
                raise ValueError("Choose a valid text channel.")
            channel = guild.get_channel(int(value))
            if not isinstance(channel, discord.TextChannel):
                raise ValueError("Choose a text channel in the selected server.")
            return channel.id

        channels = {event_type: validate_channel(raw_channels[event_type])
                    for event_type in LOG_EVENT_TYPES}
        return int(guild_id), retention_days, channels, validate_channel(weekly_channel)

    def _engagement_state(self, guild: Any) -> dict[str, Any]:
        today = time.strftime("%Y-%m-%d", time.gmtime())
        with closing(sqlite3.connect(self.db_path, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            config = conn.execute(
                "SELECT levels_enabled FROM community_config WHERE guild_id=?",
                (guild.id,),
            ).fetchone()
            totals = conn.execute(
                "SELECT COUNT(*) AS members,COALESCE(SUM(xp),0) AS total_xp "
                "FROM community_levels WHERE guild_id=?",
                (guild.id,),
            ).fetchone()
            checkins_today = conn.execute(
                "SELECT COUNT(*) FROM community_daily_checkins WHERE guild_id=? AND last_date=?",
                (guild.id, today),
            ).fetchone()[0]
            leaders = conn.execute(
                "SELECT user_id,xp FROM community_levels WHERE guild_id=? "
                "ORDER BY xp DESC,user_id LIMIT 10",
                (guild.id,),
            ).fetchall()
            rewards = conn.execute(
                "SELECT level,role_id FROM community_level_rewards WHERE guild_id=? ORDER BY level",
                (guild.id,),
            ).fetchall()
            roles = conn.execute(
                "SELECT role_id FROM community_allowed_roles WHERE guild_id=? ORDER BY role_id",
                (guild.id,),
            ).fetchall()

        leaderboard = []
        for row in leaders:
            member = guild.get_member(int(row["user_id"]))
            leaderboard.append({
                "name": member.display_name if member else "Member",
                "xp": int(row["xp"]),
            })
        level_rewards = []
        for row in rewards:
            role = guild.get_role(int(row["role_id"]))
            level_rewards.append({
                "level": int(row["level"]),
                "name": role.name if role else "Removed role",
            })
        self_roles = []
        for row in roles:
            role = guild.get_role(int(row["role_id"]))
            if role:
                self_roles.append(role.name)

        return {
            "levels_enabled": bool(config["levels_enabled"]) if config else False,
            "total_xp": int(totals["total_xp"]),
            "xp_members": int(totals["members"]),
            "daily_checkins_today": int(checkins_today),
            "leaderboard": leaderboard,
            "level_rewards": level_rewards,
            "self_roles": self_roles,
        }

    def _tickets_state(
        self, guild_id: str, status: str, search: str, category: str,
    ) -> dict[str, Any]:
        if not guild_id.isdecimal():
            return {"tickets": [], "categories": []}
        if status not in {"open", "closed", "all"}:
            raise ValueError("Choose a valid ticket status.")
        guild = self.client.get_guild(int(guild_id))
        if guild is None:
            raise ValueError("Choose a server available to the bot.")
        tickets = list_tickets(
            self.db_path, int(guild_id), status=status, search=search[:100],
            category=category[:50],
        )
        for ticket in tickets:
            member = guild.get_member(int(ticket["opener_id"]))
            channel = guild.get_channel(int(ticket["channel_id"]))
            ticket["opener_name"] = member.display_name if member else "Former member"
            ticket["channel_name"] = channel.name if channel else ""
            ticket["ticket_id"] = int(ticket["ticket_id"])
            ticket["channel_id"] = str(ticket["channel_id"])
            ticket["opener_id"] = str(ticket["opener_id"])
            if ticket["claimed_by"] is not None:
                ticket["claimed_by"] = str(ticket["claimed_by"])
        return {
            "tickets": tickets,
            "categories": list_ticket_categories(self.db_path, int(guild_id)),
        }

    @staticmethod
    def _validate_ticket_action(action: Any, body: dict[str, Any]) -> dict[str, str]:
        if not isinstance(action, str):
            raise ValueError("Choose a supported ticket action.")
        if action in {"claim", "release", "close"}:
            return {}
        if action == "rename":
            name = body.get("name")
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
                raise ValueError("Ticket names must contain 1 to 100 characters.")
            if not name.strip().isascii() or not all(
                char.isalnum() or char == "-" for char in name.strip()
            ):
                raise ValueError("Use only letters, numbers, and hyphens in ticket names.")
            return {"name": name.strip().lower()}
        if action in {"add_member", "remove_member"}:
            member_id = body.get("member_id")
            if not isinstance(member_id, str) or not member_id.isdecimal():
                raise ValueError("Enter a valid Discord member ID.")
            return {"member_id": member_id}
        if action == "reply":
            content = body.get("content")
            if not isinstance(content, str) or not 1 <= len(content.strip()) <= 2000:
                raise ValueError("Replies must contain 1 to 2,000 characters.")
            return {"content": content.strip()}
        raise ValueError("That ticket action is not supported.")

    async def _manage_ticket(
        self, guild_id: int, ticket_id: int, action: str, payload: dict[str, str],
    ) -> None:
        manager = getattr(self.client, "manage_ticket", None)
        if manager is None:
            raise ValueError("Ticket management is not available.")
        await manager(guild_id, ticket_id, action, payload)

    async def _send_announcement(
        self, guild_id: int, channel_id: int, title: str, message: str,
    ) -> None:
        guild = self.client.get_guild(guild_id)
        channel = guild.get_channel(channel_id) if guild else None
        if not isinstance(channel, discord.TextChannel):
            raise ValueError("Choose a text channel.")
        embed = discord.Embed(
            title=title,
            description=message,
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        if self.client.user:
            embed.set_author(name=str(self.client.user))
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    async def _send_message(self, guild_id: int, channel_id: int, content: str) -> None:
        guild = self.client.get_guild(guild_id)
        channel = guild.get_channel(channel_id) if guild else None
        if not isinstance(channel, discord.TextChannel):
            raise ValueError("Choose a text channel.")
        await channel.send(content, allowed_mentions=discord.AllowedMentions.none())


def start_panel(
    client: Any,
    db_path: str | Path,
    password: str,
    host: str = "127.0.0.1",
    port: int = 8080,
    message_content_enabled: bool = False,
) -> WebPanel:
    panel = WebPanel(client, db_path, password, host, port, message_content_enabled)
    panel.start()
    return panel
