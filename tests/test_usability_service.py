from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from usability_service import (
    AIProviderError,
    ai_provider_available,
    archive_message,
    generate_ai_text,
    init_usability_schema,
    search_archive,
)


class UsabilityServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "panel.sqlite3"
        init_usability_schema(self.db_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_archive_search_matches_text_and_attachment_names_with_guild_scope(self) -> None:
        archive_message(self.db_path, {
            "message_id": "10",
            "guild_id": "44",
            "channel_id": "66",
            "channel_name": "help-desk",
            "author_id": "55",
            "author": "Alex",
            "content": "The release notes are ready.",
            "attachment_files": [{
                "filename": "release-notes.pdf",
                "url": "https://cdn.discordapp.com/attachments/1/2/release-notes.pdf",
            }],
            "created_at": "2026-12-10T12:00:00+00:00",
        })
        archive_message(self.db_path, {
            "message_id": "11",
            "guild_id": "45",
            "channel_id": "67",
            "channel_name": "help-desk",
            "author_id": "56",
            "author": "Sam",
            "content": "The release notes are ready.",
            "attachment_files": [],
            "created_at": "2026-12-10T12:00:00+00:00",
        })

        text_results = search_archive(self.db_path, 44, "release notes")
        file_results = search_archive(self.db_path, 44, "release-notes.pdf")

        self.assertEqual([item["message_id"] for item in text_results], [10])
        self.assertEqual(file_results[0]["attachments"][0]["filename"], "release-notes.pdf")
        self.assertEqual(search_archive(self.db_path, 44, "missing"), [])

    def test_ai_features_are_unavailable_without_all_provider_settings(self) -> None:
        self.assertFalse(ai_provider_available({}))
        with self.assertRaisesRegex(AIProviderError, "AI_API_URL"):
            generate_ai_text("Summarize this.", {})

    def test_remote_http_provider_is_rejected(self) -> None:
        settings = {
            "AI_API_URL": "http://ai.example.test/v1/chat/completions",
            "AI_API_KEY": "test-key",
            "AI_MODEL": "test-model",
        }

        self.assertFalse(ai_provider_available(settings))
        with self.assertRaisesRegex(AIProviderError, "HTTPS"):
            generate_ai_text("Summarize this.", settings)

    def test_local_provider_is_allowed_for_development(self) -> None:
        self.assertTrue(ai_provider_available({
            "AI_API_URL": "http://localhost:9000/v1/chat/completions",
            "AI_API_KEY": "test-key",
            "AI_MODEL": "test-model",
        }))

    def test_configured_provider_returns_chat_completion_text(self) -> None:
        received: dict[str, object] = {}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                received["authorization"] = self.headers.get("Authorization")
                received["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                response = json.dumps({
                    "choices": [{"message": {"content": "A concise summary."}}],
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

            def log_message(self, format: str, *args: object) -> None:
                return

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = generate_ai_text("Summarize these messages.", {
                "AI_API_URL": f"http://127.0.0.1:{server.server_port}/v1/chat/completions",
                "AI_API_KEY": "test-key",
                "AI_MODEL": "test-model",
            })
        finally:
            server.shutdown()
            thread.join(timeout=2)
            server.server_close()

        self.assertEqual(result, "A concise summary.")
        self.assertEqual(received["authorization"], "Bearer test-key")
        self.assertEqual(received["body"]["model"], "test-model")


if __name__ == "__main__":
    unittest.main()
