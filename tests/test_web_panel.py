from __future__ import annotations

import json
import tempfile
import unittest
from datetime import UTC, datetime
from http.cookies import SimpleCookie
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from web_panel import WebPanel, resolve_panel_binding


class _FakeClient:
    guilds: list[object] = []
    user = None

    def is_ready(self) -> bool:
        return False


class WebPanelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.panel = WebPanel(
            _FakeClient(), Path(self.temp_dir.name) / "panel.sqlite3",
            "a unique test password with enough length", port=0,
            message_content_enabled=True,
        )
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
