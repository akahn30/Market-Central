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
from datetime import UTC, datetime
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
from management_service import (
    automations_for_trigger,
    cancel_scheduled_action,
    create_automation,
    create_scheduled_action,
    due_scheduled_actions,
    export_guild_configuration,
    finish_scheduled_action,
    init_management_schema,
    list_automations,
    list_scheduled_actions,
    remove_automation,
    restore_guild_configuration,
)
from ticket_service import (
    find_ticket_by_id,
    get_ticket_transcript,
    list_ticket_categories,
    list_tickets,
)
from usability_service import (
    AIProviderError,
    ai_provider_available,
    archive_message,
    generate_ai_text,
    init_usability_schema,
    search_archive,
)

log = logging.getLogger("market_central.panel")
SESSION_COOKIE = "market_central_session"
SESSION_TTL_SECONDS = 12 * 60 * 60
MAX_REQUEST_BYTES = 16 * 1024
MAX_MESSAGES = 200
MAX_BULK_MEMBERS = 25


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
        init_management_schema(self.db_path)
        init_usability_schema(self.db_path)
        self._sessions: dict[str, _Session] = {}
        self._failed_logins: dict[str, deque[float]] = {}
        self._messages: deque[dict[str, Any]] = deque(maxlen=MAX_MESSAGES)
        self._undo_actions: dict[str, dict[str, Any]] = {}
        self._ai_requests: dict[str, deque[float]] = {}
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
                elif path == "/api/archive":
                    if self._authorized() is None:
                        return
                    query = parse_qs(urlsplit(self.path).query)
                    guild_id = query.get("guild_id", [""])[0]
                    search = query.get("q", [""])[0]
                    if not guild_id.isdecimal():
                        self._json(400, {"error": "Choose a valid server."})
                        return
                    if panel.client.get_guild(int(guild_id)) is None:
                        self._json(404, {"error": "That server is not available to the bot."})
                        return
                    try:
                        messages = search_archive(panel.db_path, int(guild_id), search)
                    except sqlite3.Error:
                        log.exception("Could not search the message archive")
                        self._json(500, {"error": "The archive could not be searched."})
                    else:
                        self._json(200, {
                            "messages": messages,
                            "query": search[:100],
                            "ai_available": ai_provider_available(),
                        })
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
                elif path == "/api/management":
                    if self._authorized() is None:
                        return
                    guild_id = parse_qs(urlsplit(self.path).query).get("guild_id", [""])[0]
                    try:
                        state = panel._management_state(guild_id)
                    except ValueError as exc:
                        self._json(400, {"error": str(exc)})
                    except sqlite3.Error:
                        log.exception("Could not read management tools")
                        self._json(500, {"error": "Management tools could not be loaded."})
                    else:
                        self._json(200, state)
                elif path == "/api/backup":
                    if self._authorized() is None:
                        return
                    guild_id = parse_qs(urlsplit(self.path).query).get("guild_id", [""])[0]
                    if (
                        not guild_id.isdecimal()
                        or panel.client.get_guild(int(guild_id)) is None
                    ):
                        self._json(400, {"error": "Choose a server available to the bot."})
                        return
                    try:
                        backup = export_guild_configuration(panel.db_path, int(guild_id))
                    except (sqlite3.Error, ValueError):
                        log.exception("Could not export server configuration")
                        self._json(
                            500,
                            {"error": "The configuration backup could not be prepared."},
                        )
                    else:
                        self._download(
                            f"market-central-config-{guild_id}.json",
                            backup,
                            "application/json; charset=utf-8",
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
                elif path == "/api/undo":
                    session = self._require_write_auth()
                    if session is None:
                        return
                    undo_id = body.get("undo_id")
                    guild_id = body.get("guild_id")
                    if not isinstance(undo_id, str) or not isinstance(guild_id, str) \
                            or not guild_id.isdecimal():
                        self._json(400, {"error": "That undo action is not available."})
                        return
                    try:
                        future = asyncio.run_coroutine_threadsafe(
                            panel._undo_action(undo_id, int(guild_id)), panel.client.loop,
                        )
                        future.result(timeout=15)
                    except (ValueError, TimeoutError) as exc:
                        self._json(400, {"error": str(exc) or "The action could not be undone."})
                    except discord.HTTPException:
                        self._json(502, {"error": "Discord could not undo that action."})
                    else:
                        self._json(200, {"undone": True})
                elif path in {"/api/ai/summary", "/api/ai/draft", "/api/ai/translate"}:
                    session = self._require_write_auth()
                    if session is None:
                        return
                    if not panel._allow_ai_request(self.client_address[0]):
                        self._json(429, {"error": "Too many AI requests. Try again in a minute."})
                        return
                    content = body.get("content")
                    if not isinstance(content, str) or not content.strip() \
                            or len(content) > 8000:
                        self._json(400, {"error": "Enter up to 8,000 characters to continue."})
                        return
                    if path == "/api/ai/summary":
                        prompt = (
                            "Summarize these selected community messages into concise "
                            f"key points:\n\n{content}"
                        )
                        response_key = "summary"
                    elif path == "/api/ai/draft":
                        prompt = (
                            "Write a clear, friendly Discord announcement using this title and "
                            f"brief. Return only the announcement body:\n\n{content}"
                        )
                        response_key = "draft"
                    else:
                        language = body.get("target_language")
                        if not isinstance(language, str) or not 1 <= len(language.strip()) <= 60:
                            self._json(400, {"error": "Choose a target language."})
                            return
                        prompt = (
                            f"Translate the following message into {language.strip()}. "
                            f"Preserve its meaning and tone:\n\n{content}"
                        )
                        response_key = "translation"
                    try:
                        generated = generate_ai_text(prompt)
                    except AIProviderError as exc:
                        status = 503 if "unavailable" in str(exc).lower() else 502
                        self._json(status, {"error": str(exc)})
                    else:
                        self._json(200, {response_key: generated})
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
                        sent = future.result(timeout=15)
                    except (TimeoutError, discord.HTTPException):
                        self._json(502, {"error": "Discord could not send that message."})
                    except ValueError as exc:
                        self._json(400, {"error": str(exc)})
                    else:
                        undo_id = panel._register_message_undo(sent, int(guild_id))
                        self._json(200, {"sent": True, "undo_id": undo_id})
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
                        self._json(
                            400,
                            {"error": "Announcement titles must contain 1 to 200 characters."},
                        )
                        return
                    if not isinstance(message, str) or not 1 <= len(message.strip()) <= 3500:
                        self._json(
                            400,
                            {"error": "Announcements must contain 1 to 3,500 characters."},
                        )
                        return
                    future = asyncio.run_coroutine_threadsafe(
                        panel._send_announcement(
                            int(guild_id), int(channel_id), title.strip(), message.strip(),
                        ),
                        panel.client.loop)
                    try:
                        sent = future.result(timeout=15)
                    except (TimeoutError, discord.HTTPException):
                        self._json(502, {"error": "Discord could not post that announcement."})
                    except ValueError as exc:
                        self._json(400, {"error": str(exc)})
                    else:
                        undo_id = panel._register_message_undo(sent, int(guild_id))
                        self._json(200, {"sent": True, "undo_id": undo_id})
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
                    ticket_before = find_ticket_by_id(
                        panel.db_path, int(guild_id), int(ticket_id),
                    )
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
                        result = {"updated": True}
                        if action == "claim" and ticket_before and not (
                            ticket_before.get("claimed_by") or ticket_before.get("claimed_by_name")
                        ):
                            result["undo_id"] = panel._register_ticket_claim_undo(
                                int(guild_id), int(ticket_id),
                            )
                        self._json(200, result)
                elif path == "/api/tickets/bulk-action":
                    session = self._require_write_auth()
                    if session is None:
                        return
                    guild_id = body.get("guild_id")
                    ticket_ids = body.get("ticket_ids")
                    action = body.get("action")
                    if (
                        not isinstance(guild_id, str)
                        or not guild_id.isdecimal()
                        or not isinstance(action, str)
                        or action not in {"claim", "release"}
                        or not isinstance(ticket_ids, list)
                        or not 1 <= len(ticket_ids) <= 25
                        or any(not isinstance(item, str) or not item.isdecimal()
                               for item in ticket_ids)
                        or len(set(ticket_ids)) != len(ticket_ids)
                    ):
                        self._json(400, {
                            "error": "Select 1 to 25 unique tickets and choose claim or release.",
                        })
                        return
                    if panel.client.get_guild(int(guild_id)) is None:
                        self._json(404, {"error": "That server is not available to the bot."})
                        return
                    updated: list[str] = []
                    failed: list[dict[str, str]] = []
                    for ticket_id in ticket_ids:
                        try:
                            awaitable = panel._manage_ticket(
                                int(guild_id), int(ticket_id), str(action), {},
                            )
                            future = asyncio.run_coroutine_threadsafe(
                                awaitable, panel.client.loop,
                            )
                            future.result(timeout=30)
                            updated.append(ticket_id)
                        except TimeoutError:
                            failed.append({"ticket_id": ticket_id, "error": "Timed out."})
                        except (discord.HTTPException, ValueError) as exc:
                            failed.append({
                                "ticket_id": ticket_id,
                                "error": str(exc) or "Discord could not update this ticket.",
                            })
                    result = {"updated": updated, "failed": failed}
                    if action == "claim" and updated:
                        result["undo_id"] = panel._register_ticket_claim_undo(
                            int(guild_id), [int(item) for item in updated],
                        )
                    self._json(200, result)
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
                elif path.startswith("/api/manage/"):
                    session = self._require_write_auth()
                    if session is None:
                        return
                    try:
                        result = panel._manage_request(path, body)
                    except ValueError as exc:
                        self._json(400, {"error": str(exc)})
                        return
                    except sqlite3.Error:
                        log.exception("Could not save dashboard management action")
                        self._json(500, {"error": "The management change could not be saved."})
                        return
                    if asyncio.iscoroutine(result):
                        future = asyncio.run_coroutine_threadsafe(result, panel.client.loop)
                        try:
                            result = future.result(timeout=30)
                        except TimeoutError:
                            self._json(502, {"error": "The Discord action timed out."})
                            return
                        except (discord.HTTPException, ValueError) as exc:
                            self._json(
                                400 if isinstance(exc, ValueError) else 502,
                                {"error": str(exc) or "Discord could not apply that change."},
                            )
                            return
                    self._json(200, result if isinstance(result, dict) else {"saved": True})
                elif path == "/api/management/restore":
                    session = self._require_write_auth()
                    if session is None:
                        return
                    guild_id = body.get("guild_id")
                    raw_backup = body.get("backup")
                    if not isinstance(guild_id, str) or not guild_id.isdecimal():
                        self._json(400, {"error": "Choose a valid server."})
                        return
                    if panel.client.get_guild(int(guild_id)) is None:
                        self._json(404, {"error": "That server is not available to the bot."})
                        return
                    if body.get("confirm") is not True:
                        self._json(400, {"error": "Confirm the configuration restore to continue."})
                        return
                    if not isinstance(raw_backup, str):
                        self._json(400, {"error": "Select a valid configuration backup."})
                        return
                    try:
                        panel._validate_backup_references(
                            panel.client.get_guild(int(guild_id)), raw_backup,
                        )
                        restore_guild_configuration(panel.db_path, int(guild_id), raw_backup)
                    except ValueError as exc:
                        self._json(400, {"error": str(exc)})
                    except sqlite3.Error:
                        log.exception("Could not restore server configuration")
                        self._json(500, {"error": "The configuration could not be restored."})
                    else:
                        self._json(200, {"restored": True})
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
            self._undo_actions.clear()
            self._ai_requests.clear()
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
            "attachment_files": [
                {"filename": str(item.filename)[:200], "url": str(item.url)[:2000]}
                for item in message.attachments[:10]
            ],
            "created_at": message.created_at.isoformat(),
        }
        message_id = getattr(message, "id", None)
        if message_id is not None:
            record["message_id"] = str(message_id)
        with self._lock:
            self._messages.append(record)
        if message_id is not None:
            try:
                archive_message(self.db_path, record)
            except sqlite3.Error:
                log.exception("Could not save message to the searchable archive")

    def _register_message_undo(self, message: Any, guild_id: int) -> str | None:
        if message is None or not callable(getattr(message, "delete", None)):
            return None
        token = secrets.token_urlsafe(24)
        with self._lock:
            now = time.time()
            self._prune_undo_actions(now)
            self._undo_actions[token] = {
                "kind": "message",
                "guild_id": guild_id,
                "message": message,
                "expires_at": now + 300,
            }
        return token

    def _register_ticket_claim_undo(self, guild_id: int, ticket_ids: int | list[int]) -> str:
        token = secrets.token_urlsafe(24)
        with self._lock:
            now = time.time()
            self._prune_undo_actions(now)
            self._undo_actions[token] = {
                "kind": "ticket_release",
                "guild_id": guild_id,
                "ticket_ids": [ticket_ids] if isinstance(ticket_ids, int) else ticket_ids,
                "expires_at": now + 300,
            }
        return token

    def _prune_undo_actions(self, now: float) -> None:
        for token, action in list(self._undo_actions.items()):
            if action["expires_at"] <= now:
                self._undo_actions.pop(token, None)
        while len(self._undo_actions) >= 100:
            self._undo_actions.pop(next(iter(self._undo_actions)))

    def _allow_ai_request(self, address: str) -> bool:
        now = time.time()
        with self._lock:
            for existing_address, history in list(self._ai_requests.items()):
                while history and history[0] <= now - 60:
                    history.popleft()
                if not history:
                    self._ai_requests.pop(existing_address, None)
            history = self._ai_requests.setdefault(address, deque())
            if len(history) >= 10:
                return False
            history.append(now)
            while len(self._ai_requests) > 100:
                self._ai_requests.pop(next(iter(self._ai_requests)))
            return True

    async def _undo_action(self, token: str, guild_id: int) -> None:
        with self._lock:
            action = self._undo_actions.get(token)
            if (
                action is None
                or action["guild_id"] != guild_id
                or action["expires_at"] <= time.time()
            ):
                self._undo_actions.pop(token, None)
                raise ValueError("That undo action has expired or is no longer available.")
        if action["kind"] == "message":
            await action["message"].delete()
        elif action["kind"] == "ticket_release":
            for ticket_id in action["ticket_ids"]:
                await self._manage_ticket(guild_id, ticket_id, "release", {})
        else:
            raise ValueError("That undo action is not supported.")
        with self._lock:
            self._undo_actions.pop(token, None)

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

    @staticmethod
    def _validate_backup_references(guild: Any, raw_backup: str) -> None:
        try:
            backup = json.loads(raw_backup)
        except json.JSONDecodeError:
            return
        tables = backup.get("tables") if isinstance(backup, dict) else None
        if not isinstance(tables, dict):
            return
        channel_fields = {
            "welcome_channel_id", "panel_channel_id", "ticket_category_id",
            "ticket_log_channel_id", "levels_channel_id", "referral_channel_id",
            "voice_trigger_id", "voice_category_id", "mod_log_channel_id",
            "partner_channel_id", "directory_channel_id", "intro_channel_id",
            "starboard_channel_id", "birthday_channel_id", "weekly_channel_id",
            "channel_id",
        }
        role_fields = {"staff_role_id", "onboarding_role_id"}
        for records in tables.values():
            if not isinstance(records, list):
                continue
            for record in records:
                if not isinstance(record, dict):
                    continue
                for field in channel_fields:
                    value = record.get(field)
                    if value is None:
                        continue
                    if type(value) is not int or guild.get_channel(value) is None:
                        raise ValueError(
                            "The backup references a channel that is not in this server."
                        )
                for field in role_fields:
                    value = record.get(field)
                    if value is None:
                        continue
                    if type(value) is not int or guild.get_role(value) is None:
                        raise ValueError(
                            "The backup references a role that is not in this server."
                        )

    def _management_state(self, guild_id: str) -> dict[str, Any]:
        if not guild_id.isdecimal():
            return {
                "guild_id": None, "channels": [], "roles": [], "members": [],
                "automations": [], "scheduled": [],
                "health": {"score": 0, "suggestions": []},
            }
        guild = self.client.get_guild(int(guild_id))
        if guild is None:
            raise ValueError("Choose a server available to the bot.")
        roles = [
            {"id": str(role.id), "name": role.name}
            for role in guild.roles
            if not role.is_default() and not role.managed
        ]
        members = [
            {"id": str(member.id), "name": member.display_name}
            for member in list(guild.members)[:200]
            if not member.bot
        ]
        suggestions: list[str] = []
        score = 100
        if not self.client.is_ready():
            score -= 35
            suggestions.append("Reconnect the bot to Discord.")
        if not getattr(getattr(guild, "me", None), "guild_permissions", None):
            score -= 25
            suggestions.append("Check the bot's server permissions.")
        if not guild.text_channels:
            score -= 15
            suggestions.append("Create a text channel the bot can access.")
        if not self.message_content_enabled:
            score -= 10
            suggestions.append("Enable Message Content Intent only if your features need it.")
        if not suggestions:
            suggestions.append("No immediate setup issues were detected.")
        return {
            "guild_id": str(guild.id),
            "bot_name": str(self.client.user) if self.client.user else "Market Central",
            "channels": [
                {"id": str(channel.id), "name": channel.name}
                for channel in guild.text_channels
            ],
            "roles": roles,
            "members": members,
            "members_limited": len(guild.members) > 200,
            "members_intent_enabled": bool(
                getattr(getattr(self.client, "intents", None), "members", False)
            ),
            "automations": list_automations(self.db_path, guild.id),
            "scheduled": list_scheduled_actions(self.db_path, guild.id),
            "health": {"score": max(0, score), "suggestions": suggestions},
        }

    def _manage_request(self, path: str, body: dict[str, Any]) -> Any:
        guild_id = body.get("guild_id")
        if not isinstance(guild_id, str) or not guild_id.isdecimal():
            raise ValueError("Choose a valid server.")
        guild = self.client.get_guild(int(guild_id))
        if guild is None:
            raise ValueError("Choose a server available to the bot.")

        def text_channel(value: Any) -> discord.TextChannel:
            if not isinstance(value, str) or not value.isdecimal():
                raise ValueError("Choose a valid text channel.")
            channel = guild.get_channel(int(value))
            if not isinstance(channel, discord.TextChannel):
                raise ValueError("Choose a text channel in the selected server.")
            return channel

        if path == "/api/manage/schedule":
            channel = text_channel(body.get("channel_id"))
            action_type = body.get("action_type")
            title = body.get("title", "")
            content = body.get("content")
            run_at_raw = body.get("run_at")
            if action_type not in {"announcement", "reminder"}:
                raise ValueError("Choose an announcement or reminder.")
            if not isinstance(title, str) or len(title.strip()) > 200:
                raise ValueError("Titles must contain 1 to 200 characters.")
            if not isinstance(content, str) or not 1 <= len(content.strip()) <= 3500:
                raise ValueError("Scheduled messages must contain 1 to 3,500 characters.")
            if action_type == "announcement" and not title.strip():
                raise ValueError("Announcements need a title.")
            if not isinstance(run_at_raw, str):
                raise ValueError("Choose a valid date and time.")
            try:
                run_at = datetime.fromisoformat(run_at_raw.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError("Choose a valid date and time.") from exc
            action_id = create_scheduled_action(
                self.db_path, guild.id, channel.id, action_type,
                title.strip(), content.strip(), run_at,
            )
            return {"scheduled": True, "action_id": action_id}
        if path == "/api/manage/schedule/delete":
            action_id = body.get("action_id")
            if type(action_id) is not int or action_id < 1:
                raise ValueError("Choose a valid scheduled post.")
            if body.get("confirm") is not True:
                raise ValueError("Confirm cancelling this scheduled post.")
            if not cancel_scheduled_action(self.db_path, guild.id, action_id):
                raise ValueError("That scheduled post is no longer pending.")
            return {"cancelled": True}
        if path == "/api/manage/automation":
            channel = text_channel(body.get("channel_id"))
            trigger = body.get("trigger")
            content = body.get("content")
            if not isinstance(content, str) or not 1 <= len(content.strip()) <= 500:
                raise ValueError("Automation messages must contain 1 to 500 characters.")
            automation_id = create_automation(
                self.db_path, guild.id, channel.id, trigger, content.strip(),
            )
            return {"created": True, "automation_id": automation_id}
        if path == "/api/manage/automation/delete":
            automation_id = body.get("automation_id")
            if type(automation_id) is not int or automation_id < 1:
                raise ValueError("Choose a valid automation.")
            if body.get("confirm") is not True:
                raise ValueError("Confirm removing this automation.")
            if not remove_automation(self.db_path, guild.id, automation_id):
                raise ValueError("That automation is no longer available.")
            return {"deleted": True}
        if path == "/api/manage/create_channel":
            name = body.get("name")
            if (
                not isinstance(name, str) or not 1 <= len(name.strip()) <= 100
                or not all(char.isalnum() or char in "-_" for char in name.strip())
            ):
                raise ValueError("Use 1 to 100 letters, numbers, hyphens, or underscores.")
            if not guild.me or not guild.me.guild_permissions.manage_channels:
                raise ValueError("The bot needs Manage Channels permission.")
            return self._create_text_channel(guild, name.strip().lower())
        if path == "/api/manage/create_role":
            name = body.get("name")
            if (
                not isinstance(name, str) or not 1 <= len(name.strip()) <= 100
                or not all(char.isalnum() or char in " -_" for char in name.strip())
            ):
                raise ValueError("Use 1 to 100 letters, numbers, spaces, hyphens, or underscores.")
            if not guild.me or not guild.me.guild_permissions.manage_roles:
                raise ValueError("The bot needs Manage Roles permission.")
            return self._create_role(guild, name.strip())
        if path == "/api/manage/member_roles":
            role_id = body.get("role_id")
            member_ids = body.get("member_ids")
            action = body.get("action")
            if not isinstance(role_id, str) or not role_id.isdecimal():
                raise ValueError("Choose a valid role.")
            role = guild.get_role(int(role_id))
            if role is None or role.is_default() or role.managed:
                raise ValueError("Choose a manageable role from this server.")
            if action not in {"add", "remove"}:
                raise ValueError("Choose whether to add or remove the role.")
            if not isinstance(member_ids, list) or not 1 <= len(member_ids) <= MAX_BULK_MEMBERS:
                raise ValueError(f"Select between 1 and {MAX_BULK_MEMBERS} members.")
            if any(
                not isinstance(member_id, str) or not member_id.isdecimal()
                for member_id in member_ids
            ) or len(set(member_ids)) != len(member_ids):
                raise ValueError("Select valid, unique members.")
            if body.get("confirm") is not True:
                raise ValueError("Confirm the bulk role change to continue.")
            me = guild.me
            if not me or not me.guild_permissions.manage_roles or role >= me.top_role:
                raise ValueError("The bot cannot manage this role. Check its role hierarchy.")
            members = [guild.get_member(int(member_id)) for member_id in member_ids]
            if any(member is None or member.bot for member in members):
                raise ValueError("Every selected member must be a human member of this server.")
            if any(member.top_role >= me.top_role for member in members):
                raise ValueError("The bot cannot manage selected members at or above its role.")
            return self._apply_bulk_role(members, role, action)
        if path == "/api/manage/identity":
            name = body.get("name")
            status = body.get("status")
            if not isinstance(name, str) or not 2 <= len(name.strip()) <= 32:
                raise ValueError("Bot names must contain 2 to 32 characters.")
            if not isinstance(status, str) or len(status.strip()) > 128:
                raise ValueError("Bot status must contain 0 to 128 characters.")
            return self._update_bot_identity(name.strip(), status.strip())
        raise ValueError("That management action is not supported.")

    async def _create_text_channel(self, guild: Any, name: str) -> dict[str, Any]:
        channel = await guild.create_text_channel(
            name, reason="Created from the operations panel",
        )
        return {"created": True, "channel_id": str(channel.id), "name": channel.name}

    async def _create_role(self, guild: Any, name: str) -> dict[str, Any]:
        role = await guild.create_role(name=name, reason="Created from the operations panel")
        return {"created": True, "role_id": str(role.id), "name": role.name}

    async def _apply_bulk_role(
        self, members: list[Any], role: Any, action: str,
    ) -> dict[str, Any]:
        results = await asyncio.gather(
            *(
                member.add_roles(role, reason="Dashboard bulk role update")
                if action == "add"
                else member.remove_roles(role, reason="Dashboard bulk role update")
                for member in members
            ),
            return_exceptions=True,
        )
        updated = sum(not isinstance(result, BaseException) for result in results)
        if updated != len(members):
            raise ValueError(
                f"Role updated for {updated} of {len(members)} selected members; "
                "review server permissions and retry any remaining members."
            )
        return {"updated": updated}

    async def _update_bot_identity(self, name: str, status: str) -> dict[str, Any]:
        user = self.client.user
        if user is None:
            raise ValueError("The bot is not connected.")
        if str(user) != name:
            await user.edit(username=name)
        activity = discord.Game(name=status) if status else None
        await self.client.change_presence(activity=activity)
        return {"updated": True}

    async def run_due_scheduled_actions(self) -> None:
        for action in due_scheduled_actions(self.db_path, datetime.now(UTC)):
            guild = self.client.get_guild(int(action["guild_id"]))
            channel = guild.get_channel(int(action["channel_id"])) if guild else None
            try:
                if not isinstance(channel, discord.TextChannel):
                    raise ValueError("The scheduled destination channel is unavailable.")
                if action["action_type"] == "announcement":
                    await self._send_announcement(
                        int(action["guild_id"]), int(action["channel_id"]),
                        action["title"], action["content"],
                    )
                else:
                    await self._send_message(
                        int(action["guild_id"]), int(action["channel_id"]), action["content"],
                    )
            except (discord.HTTPException, ValueError):
                log.exception("Scheduled dashboard action %s failed", action["action_id"])
                finish_scheduled_action(self.db_path, int(action["action_id"]), "failed")
            else:
                finish_scheduled_action(self.db_path, int(action["action_id"]), "sent")

    async def run_member_join_automations(self, member: Any) -> None:
        for automation in automations_for_trigger(
            self.db_path, member.guild.id, "member_join",
        ):
            channel = member.guild.get_channel(int(automation["channel_id"]))
            if not isinstance(channel, discord.TextChannel):
                continue
            content = automation["content"].replace("{member}", member.display_name)
            content = content.replace("{server}", member.guild.name)
            try:
                await channel.send(content, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                log.exception(
                    "Member-join automation failed in guild %s",
                    member.guild.id,
                )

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
    ) -> Any:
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
        return await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())

    async def _send_message(self, guild_id: int, channel_id: int, content: str) -> Any:
        guild = self.client.get_guild(guild_id)
        channel = guild.get_channel(channel_id) if guild else None
        if not isinstance(channel, discord.TextChannel):
            raise ValueError("Choose a text channel.")
        embed = discord.Embed(
            description=content,
            color=discord.Color.green(),
            timestamp=discord.utils.utcnow(),
        )
        if self.client.user:
            embed.set_author(name=str(self.client.user))
        else:
            embed.set_footer(text="Market Central")
        return await channel.send(
            embed=embed,
            allowed_mentions=discord.AllowedMentions.none(),
        )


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
