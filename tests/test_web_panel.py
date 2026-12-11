from __future__ import annotations

import asyncio
import csv
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from http.cookies import SimpleCookie
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import discord

from audit_service import LOG_EVENT_TYPES, init_audit_schema, record_audit_event
from community_features import init_community_db
from ticket_service import init_ticket_schema, save_ticket_transcript
from web_panel import WebPanel, resolve_panel_binding


class _FakeClient:
    guilds: list[object] = []
    user = None

    def is_ready(self) -> bool:
        return False

    def get_guild(self, guild_id: int) -> object | None:
        return next((guild for guild in self.guilds if guild.id == guild_id), None)


class _FakeGuild:
    id = 44
    name = "Market Server"
    text_channels: list[object] = []

    def __init__(self) -> None:
        self.channels: dict[int, object] = {}
        self.members = {
            55: SimpleNamespace(display_name="First member"),
            56: SimpleNamespace(display_name="Second member"),
        }
        self.roles = {
            77: SimpleNamespace(name="Level regular"),
            78: SimpleNamespace(name="Maker"),
        }

    def get_member(self, member_id: int) -> object | None:
        return self.members.get(member_id)

    def get_role(self, role_id: int) -> object | None:
        return self.roles.get(role_id)

    def get_channel(self, channel_id: int) -> object | None:
        return self.channels.get(channel_id)


class _FakeTextChannel:
    id = 66
    name = "audit-logs"

    def __init__(self) -> None:
        self.sent: dict[str, object] = {}

    async def send(self, **kwargs: object) -> None:
        self.sent = kwargs


class _FakeManageRole:
    id = 77
    name = "Managed role"
    managed = False

    def is_default(self) -> bool:
        return False

    def __ge__(self, other: object) -> bool:
        return False


class WebPanelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.panel = WebPanel(
            _FakeClient(), Path(self.temp_dir.name) / "panel.sqlite3",
            "a unique test password with enough length", port=0,
            message_content_enabled=True,
        )
        with closing(sqlite3.connect(self.panel.db_path)) as conn:
            init_audit_schema(conn)
            conn.commit()
        self.panel.start()
        self.base_url = f"http://127.0.0.1:{self.panel._server.server_port}"
        self.origin = self.base_url

    def tearDown(self) -> None:
        self.panel.stop()
        self.temp_dir.cleanup()

    def _request(
        self,
        path: str,
        method: str = "GET",
        body: dict[str, object] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, object], object]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = Request(f"{self.base_url}{path}", data=data, method=method, headers=headers or {})
        try:
            response = urlopen(request, timeout=3)
        except HTTPError as error:
            response = error
        try:
            return response.status, json.loads(response.read()), response.headers
        finally:
            response.close()

    def _login(self) -> tuple[str, str]:
        status, result, headers = self._request(
            "/api/login", "POST", {"password": "a unique test password with enough length"},
            {"Origin": self.origin},
        )
        self.assertEqual(status, 200)
        cookie = SimpleCookie()
        cookie.load(headers["Set-Cookie"])
        return cookie["market_central_session"].value, str(result["csrf"])

    def test_api_requires_login_and_csrf_for_logout(self) -> None:
        status, result, _ = self._request("/api/session")
        self.assertEqual(status, 401)
        self.assertFalse(result["authenticated"])
        status, _, _ = self._request(
            "/api/announce", "POST",
            {"guild_id": "44", "channel_id": "66", "title": "Update", "message": "Hello"},
            {"Origin": self.origin},
        )
        self.assertEqual(status, 401)

        token, csrf = self._login()
        cookie = {"Cookie": f"market_central_session={token}", "Origin": self.origin}
        status, result, _ = self._request("/api/session", headers={"Cookie": cookie["Cookie"]})
        self.assertEqual(status, 200)
        self.assertTrue(result["authenticated"])

        status, _, _ = self._request("/api/logout", "POST", {}, cookie)
        self.assertEqual(status, 403)
        status, result, _ = self._request(
            "/api/logout", "POST", {}, {**cookie, "X-CSRF-Token": csrf})
        self.assertEqual(status, 200)
        self.assertFalse(result["authenticated"])

    def test_announcement_rejects_empty_title_before_dispatch(self) -> None:
        token, csrf = self._login()
        status, result, _ = self._request(
            "/api/announce", "POST",
            {"guild_id": "44", "channel_id": "66", "title": " ", "message": "Hello"},
            {
                "Cookie": f"market_central_session={token}",
                "Origin": self.origin,
                "X-CSRF-Token": csrf,
            },
        )
        self.assertEqual(status, 400)
        self.assertIn("title", result["error"])

    def test_announcement_uses_embed_and_disables_mentions(self) -> None:
        channel = _FakeTextChannel()
        guild = SimpleNamespace(
            get_channel=lambda channel_id: channel if channel_id == 66 else None,
        )
        client = SimpleNamespace(
            get_guild=lambda guild_id: guild if guild_id == 44 else None,
            user=None,
        )
        panel = WebPanel(
            client, Path(self.temp_dir.name) / "announce.sqlite3",
            "a unique test password with enough length",
        )
        with patch("web_panel.discord.TextChannel", _FakeTextChannel):
            asyncio.run(panel._send_announcement(44, 66, "Update", "@everyone check this"))

        embed = channel.sent["embed"]
        self.assertEqual(embed.title, "Update")
        self.assertEqual(embed.description, "@everyone check this")
        self.assertEqual(
            channel.sent["allowed_mentions"].to_dict(),
            discord.AllowedMentions.none().to_dict(),
        )

    def test_panel_message_uses_branded_embed_and_disables_mentions(self) -> None:
        channel = _FakeTextChannel()
        guild = SimpleNamespace(
            get_channel=lambda channel_id: channel if channel_id == 66 else None,
        )
        client = SimpleNamespace(
            get_guild=lambda guild_id: guild if guild_id == 44 else None,
            user=None,
        )
        panel = WebPanel(
            client, Path(self.temp_dir.name) / "message.sqlite3",
            "a unique test password with enough length",
        )
        with patch("web_panel.discord.TextChannel", _FakeTextChannel):
            asyncio.run(panel._send_message(44, 66, "@everyone hello"))

        embed = channel.sent["embed"]
        self.assertEqual(embed.description, "@everyone hello")
        self.assertEqual(embed.footer.text, "Market Central")
        self.assertEqual(
            channel.sent["allowed_mentions"].to_dict(),
            discord.AllowedMentions.none().to_dict(),
        )

    def test_state_includes_xp_checkins_and_safe_role_names(self) -> None:
        guild = _FakeGuild()
        self.panel.client.guilds = [guild]
        init_community_db(self.panel.db_path)
        with closing(sqlite3.connect(self.panel.db_path)) as conn:
            conn.executescript("""
                CREATE TABLE market_listings(guild_id INTEGER, status TEXT);
                CREATE TABLE tickets(guild_id INTEGER, status TEXT);
                INSERT INTO community_config(guild_id,levels_enabled) VALUES(44,1);
                INSERT INTO community_levels(guild_id,user_id,xp)
                    VALUES(44,55,120),(44,56,80);
                INSERT INTO community_daily_checkins(
                    guild_id,user_id,last_date,streak,total_checkins)
                    VALUES(44,55,date('now'),1,1);
                INSERT INTO community_level_rewards(guild_id,level,role_id) VALUES(44,2,77);
                INSERT INTO community_allowed_roles(guild_id,role_id,added_by,created_at)
                    VALUES(44,78,99,'2026-01-01');
            """)
            conn.commit()

        state = self.panel._state("44")
        self.assertEqual(state["engagement"]["xp_members"], 2)
        self.assertEqual(state["engagement"]["total_xp"], 200)
        self.assertEqual(state["engagement"]["daily_checkins_today"], 1)
        self.assertEqual(state["engagement"]["leaderboard"][0]["name"], "First member")
        self.assertEqual(state["engagement"]["level_rewards"], [
            {"level": 2, "name": "Level regular"},
        ])
        self.assertEqual(state["engagement"]["self_roles"], ["Maker"])

    def test_ticket_api_lists_filters_and_returns_saved_transcript(self) -> None:
        guild = _FakeGuild()
        guild.channels[66] = SimpleNamespace(name="ticket-first-member")
        self.panel.client.guilds = [guild]
        with closing(sqlite3.connect(self.panel.db_path)) as conn:
            init_ticket_schema(conn)
            conn.execute(
                "INSERT INTO tickets(guild_id,channel_id,opener_id,subject,created_at,category) "
                "VALUES(44,66,55,'Cannot sign in','2026-02-01T10:00:00+00:00','Account')"
            )
            conn.execute(
                "INSERT INTO ticket_categories(guild_id,name,created_at) VALUES(44,'Account','now')"
            )
            conn.commit()
        save_ticket_transcript(self.panel.db_path, 1, "Member: I cannot sign in")
        token, _ = self._login()
        cookie = {"Cookie": f"market_central_session={token}"}

        status, result, _ = self._request("/api/tickets?guild_id=44&status=open", headers=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(result["categories"], ["Account"])
        ticket = result["tickets"][0]
        self.assertEqual(ticket["opener_name"], "First member")
        self.assertEqual(ticket["channel_name"], "ticket-first-member")

        status, result, _ = self._request(
            "/api/tickets?guild_id=44&search=missing", headers=cookie,
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["tickets"], [])

        status, result, _ = self._request(
            "/api/tickets/transcript?guild_id=44&ticket_id=1", headers=cookie,
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["transcript"], "Member: I cannot sign in")

    def test_ticket_mutations_require_existing_write_authentication(self) -> None:
        status, result, _ = self._request(
            "/api/tickets/action", "POST",
            {"guild_id": "44", "ticket_id": "1", "action": "claim"},
            {"Origin": self.origin},
        )
        self.assertEqual(status, 401)
        self.assertIn("Sign in", result["error"])
        token, csrf = self._login()
        status, result, _ = self._request(
            "/api/tickets/action", "POST",
            {"guild_id": "44", "ticket_id": "1", "action": "claim"},
            {"Origin": self.origin, "Cookie": f"market_central_session={token}"},
        )
        self.assertEqual(status, 403)
        self.assertIn("token", result["error"])
        status, result, _ = self._request(
            "/api/tickets/action", "POST",
            {"guild_id": "44", "ticket_id": "1", "action": []},
            {
                "Origin": self.origin,
                "Cookie": f"market_central_session={token}",
                "X-CSRF-Token": csrf,
            },
        )
        self.assertEqual(status, 400)
        self.assertIn("supported", result["error"])

    def test_logging_settings_require_csrf_and_export_retained_events(self) -> None:
        guild = _FakeGuild()
        guild.channels[66] = _FakeTextChannel()
        self.panel.client.guilds = [guild]
        token, csrf = self._login()
        cookie = f"market_central_session={token}"
        payload = {
            "guild_id": "44",
            "retention_days": 30,
            "weekly_channel_id": "66",
            "channels": {event_type: "66" for event_type in LOG_EVENT_TYPES},
        }

        with patch("web_panel.discord.TextChannel", _FakeTextChannel):
            status, result, _ = self._request(
                "/api/logging/config", "POST", payload,
                {"Cookie": cookie, "Origin": self.origin},
            )
            self.assertEqual(status, 403)
            self.assertIn("token", result["error"])

            status, result, _ = self._request(
                "/api/logging/config", "POST", payload,
                {
                    "Cookie": cookie,
                    "Origin": self.origin,
                    "X-CSRF-Token": csrf,
                },
            )
            self.assertEqual(status, 200)
            self.assertTrue(result["saved"])

        record_audit_event(self.panel.db_path, 44, "message_edit", "Updated a post")
        status, result, _ = self._request(
            "/api/logging?guild_id=44", headers={"Cookie": cookie},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["settings"]["retention_days"], 30)
        self.assertEqual(result["settings"]["channels"]["message_edit"], "66")
        self.assertEqual(result["logs"][0]["detail"], "Updated a post")

        request = Request(
            f"{self.base_url}/api/logs/export?guild_id=44",
            headers={"Cookie": cookie},
        )
        with urlopen(request, timeout=3) as response:
            self.assertEqual(response.status, 200)
            self.assertIn("attachment;", response.headers["Content-Disposition"])
            exported = list(csv.DictReader(io.StringIO(response.read().decode("utf-8"))))
        self.assertEqual(exported[0]["event_type"], "message_edit")
        self.assertEqual(exported[0]["detail"], "Updated a post")

    def test_scheduled_management_actions_require_login_csrf_and_valid_guild_channel(self) -> None:
        guild = _FakeGuild()
        channel = _FakeTextChannel()
        guild.channels[66] = channel
        guild.roles = []
        guild.members = []
        self.panel.client.guilds = [guild]
        payload = {
            "guild_id": "44",
            "channel_id": "66",
            "action_type": "reminder",
            "title": "",
            "content": "The event starts soon.",
            "run_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
        }
        status, result, _ = self._request(
            "/api/manage/schedule", "POST", payload, {"Origin": self.origin},
        )
        self.assertEqual(status, 401)
        self.assertIn("Sign in", result["error"])

        token, csrf = self._login()
        headers = {"Cookie": f"market_central_session={token}", "Origin": self.origin}
        status, result, _ = self._request("/api/manage/schedule", "POST", payload, headers)
        self.assertEqual(status, 403)
        self.assertIn("token", result["error"])

        with patch("web_panel.discord.TextChannel", _FakeTextChannel):
            status, result, _ = self._request(
                "/api/manage/schedule", "POST", payload,
                {**headers, "X-CSRF-Token": csrf},
            )
        self.assertEqual(status, 200)
        self.assertTrue(result["scheduled"])
        state = self.panel._management_state("44")
        self.assertEqual(state["scheduled"][0]["content"], "The event starts soon.")

    def test_configuration_restore_requires_csrf_and_explicit_confirmation(self) -> None:
        guild = _FakeGuild()
        self.panel.client.guilds = [guild]
        token, csrf = self._login()
        headers = {
            "Cookie": f"market_central_session={token}",
            "Origin": self.origin,
            "X-CSRF-Token": csrf,
        }
        backup = {
            "format": "market-central-config",
            "version": 1,
            "guild_id": "44",
            "tables": {},
        }
        payload = {"guild_id": "44", "backup": json.dumps(backup), "confirm": True}
        status, result, _ = self._request(
            "/api/management/restore", "POST", payload,
            {key: value for key, value in headers.items() if key != "X-CSRF-Token"},
        )
        self.assertEqual(status, 403)
        self.assertIn("token", result["error"])

        payload["confirm"] = False
        status, result, _ = self._request(
            "/api/management/restore", "POST", payload, headers,
        )
        self.assertEqual(status, 400)
        self.assertIn("Confirm", result["error"])

        payload["confirm"] = True
        backup["tables"] = {"guild_config": [{"welcome_channel_id": 999}]}
        payload["backup"] = json.dumps(backup)
        status, result, _ = self._request(
            "/api/management/restore", "POST", payload, headers,
        )
        self.assertEqual(status, 400)
        self.assertIn("not in this server", result["error"])

        backup["tables"] = {}
        payload["backup"] = json.dumps(backup)
        payload["confirm"] = True
        status, result, _ = self._request(
            "/api/management/restore", "POST", payload, headers,
        )
        self.assertEqual(status, 200)
        self.assertTrue(result["restored"])

    def test_bulk_role_updates_are_capped_and_require_confirmation(self) -> None:
        guild = _FakeGuild()
        guild.roles = {77: _FakeManageRole()}
        self.panel.client.guilds = [guild]
        base = {
            "guild_id": "44",
            "role_id": "77",
            "member_ids": [str(member_id) for member_id in range(100, 126)],
            "action": "add",
        }
        with self.assertRaisesRegex(ValueError, "between 1 and 25"):
            self.panel._manage_request("/api/manage/member_roles", base)

        base["member_ids"] = ["100"]
        with self.assertRaisesRegex(ValueError, "Confirm"):
            self.panel._manage_request("/api/manage/member_roles", base)

    def test_login_rejects_cross_origin_and_rate_limits_bad_passwords(self) -> None:
        status, _, _ = self._request(
            "/api/login", "POST", {"password": "a unique test password with enough length"},
            {"Origin": "https://other.example"},
        )
        self.assertEqual(status, 403)
        for _ in range(5):
            status, _, _ = self._request(
                "/api/login", "POST", {"password": "incorrect password"},
                {"Origin": self.origin},
            )
            self.assertEqual(status, 401)
        status, _, _ = self._request(
            "/api/login", "POST", {"password": "a unique test password with enough length"},
            {"Origin": self.origin},
        )
        self.assertEqual(status, 429)

    def test_message_buffer_is_bounded_and_ignores_direct_messages(self) -> None:
        guild = SimpleNamespace(id=44, name="Market Server")
        author = SimpleNamespace(id=55, bot=False, display_name="Seller")
        channel = SimpleNamespace(id=66, name="market-chat")
        message = SimpleNamespace(
            guild=guild, author=author, channel=channel, content="hello",
            attachments=[], created_at=datetime.now(UTC),
        )
        for _ in range(201):
            self.panel.capture_message(message)
        self.assertEqual(len(self.panel._messages), 200)
        self.assertEqual(self.panel._messages[-1]["content"], "hello")

        message.guild = None
        self.panel.capture_message(message)
        self.assertEqual(len(self.panel._messages), 200)
        self.panel.stop()
        self.assertEqual(len(self.panel._messages), 0)

    def test_searchable_archive_is_authenticated_and_returns_attachment_metadata(self) -> None:
        guild = _FakeGuild()
        self.panel.client.guilds = [guild]
        message = SimpleNamespace(
            id=9001,
            guild=guild,
            author=SimpleNamespace(bot=False, id=55, display_name="First member"),
            channel=SimpleNamespace(id=66, name="help"),
            content="Release is ready",
            attachments=[SimpleNamespace(
                filename="release-notes.pdf",
                url="https://cdn.discordapp.com/attachments/1/2/release-notes.pdf",
            )],
            created_at=datetime.now(UTC),
        )
        self.panel.capture_message(message)

        status, _, _ = self._request("/api/archive?guild_id=44")
        self.assertEqual(status, 401)

        token, _ = self._login()
        status, result, _ = self._request(
            "/api/archive?guild_id=44&q=release-notes.pdf",
            headers={"Cookie": f"market_central_session={token}"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(result["messages"][0]["message_id"], 9001)
        self.assertEqual(
            result["messages"][0]["attachments"][0]["filename"], "release-notes.pdf",
        )
        self.assertTrue(result["messages"][0]["content"].startswith("Release is ready"))

    def test_bulk_ticket_action_is_authenticated_and_limited_to_reversible_actions(self) -> None:
        status, _, _ = self._request(
            "/api/tickets/bulk-action", "POST",
            {"guild_id": "44", "ticket_ids": ["1"], "action": "claim"},
            {"Origin": self.origin},
        )
        self.assertEqual(status, 401)

        token, csrf = self._login()
        headers = {
            "Cookie": f"market_central_session={token}",
            "Origin": self.origin,
            "X-CSRF-Token": csrf,
        }
        status, _, _ = self._request(
            "/api/tickets/bulk-action", "POST",
            {"guild_id": "44", "ticket_ids": ["1"], "action": "close"},
            headers,
        )
        self.assertEqual(status, 400)
        status, _, _ = self._request(
            "/api/tickets/bulk-action", "POST",
            {
                "guild_id": "44",
                "ticket_ids": [str(item) for item in range(26)],
                "action": "claim",
            },
            headers,
        )
        self.assertEqual(status, 400)

    def test_password_must_be_long_enough(self) -> None:
        with self.assertRaises(ValueError):
            WebPanel(_FakeClient(), "missing.sqlite3", "short")

    def test_railway_port_uses_public_interface_and_assigned_port(self) -> None:
        self.assertEqual(
            resolve_panel_binding({"PORT": "43129", "PANEL_PORT": "8080"}),
            ("0.0.0.0", 43129),
        )
        self.assertEqual(
            resolve_panel_binding({"PANEL_PORT": "9090"}),
            ("127.0.0.1", 9090),
        )
        self.assertEqual(
            resolve_panel_binding({"PORT": "43129", "PANEL_HOST": "127.0.0.1"}),
            ("127.0.0.1", 43129),
        )

    def test_panel_serves_dashboard_assets_without_authentication(self) -> None:
        with urlopen(f"{self.base_url}/", timeout=3) as response:
            self.assertEqual(response.status, 200)
            page = response.read().decode("utf-8")
        self.assertIn("Market Central | Operations", page)
        self.assertIn("Announcement", page)
        self.assertIn('id="engagement"', page)
        self.assertIn('id="tickets"', page)
        with urlopen(f"{self.base_url}/assets/panel.js", timeout=3) as response:
            script = response.read().decode("utf-8")
        self.assertIn("/api/tickets/action", script)
        self.assertIn("View transcript", script)
        with urlopen(f"{self.base_url}/assets/panel.css", timeout=3) as response:
            self.assertEqual(response.status, 200)
            stylesheet = response.read().decode("utf-8")
        self.assertIn("--mint", stylesheet)

    def test_public_listener_requires_https_proxy_header(self) -> None:
        external = WebPanel(
            _FakeClient(), Path(self.temp_dir.name) / "external.sqlite3",
            "a unique test password with enough length", host="0.0.0.0", port=0,
        )
        external.start()
        try:
            url = f"http://127.0.0.1:{external._server.server_port}/api/session"
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(url), timeout=3)
            self.assertEqual(error.exception.code, 400)
            error.exception.close()
            request = Request(url, headers={"X-Forwarded-Proto": "https"})
            with self.assertRaises(HTTPError) as error:
                urlopen(request, timeout=3)
            self.assertEqual(error.exception.code, 401)
            error.exception.close()
        finally:
            external.stop()


if __name__ == "__main__":
    unittest.main()
