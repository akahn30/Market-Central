from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from ticket_service import (
    add_ticket_category,
    claim_ticket,
    find_ticket_by_id,
    get_ticket_transcript,
    init_ticket_schema,
    list_ticket_categories,
    list_tickets,
    mark_ticket_closed,
    release_ticket,
    remove_ticket_category,
    save_ticket_transcript,
    set_ticket_rating,
)


class TicketServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "tickets.sqlite3"
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                "CREATE TABLE tickets(ticket_id INTEGER PRIMARY KEY AUTOINCREMENT,"
                "guild_id INTEGER NOT NULL,channel_id INTEGER NOT NULL UNIQUE,"
                "opener_id INTEGER NOT NULL,subject TEXT NOT NULL,status TEXT NOT NULL "
                "DEFAULT 'open',created_at TEXT NOT NULL,closed_at TEXT)"
            )
            conn.execute(
                "INSERT INTO tickets(guild_id,channel_id,opener_id,subject,created_at) "
                "VALUES(44,66,55,'Cannot sign in','2026-02-01T10:00:00+00:00')"
            )
            init_ticket_schema(conn)
            conn.commit()
        finally:
            conn.close()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_existing_ticket_schema_is_migrated_and_categories_are_managed(self) -> None:
        ticket = find_ticket_by_id(self.db_path, 44, 1)
        self.assertEqual(ticket["category"], "General")
        self.assertIsNone(ticket["claimed_by"])
        add_ticket_category(self.db_path, 44, "Billing")
        self.assertEqual(list_ticket_categories(self.db_path, 44), ["Billing"])
        with self.assertRaisesRegex(ValueError, "already exists"):
            add_ticket_category(self.db_path, 44, "billing")
        self.assertTrue(remove_ticket_category(self.db_path, 44, "BILLING"))
        self.assertEqual(list_ticket_categories(self.db_path, 44), [])
        for index in range(25):
            add_ticket_category(self.db_path, 44, f"Topic {index}")
        with self.assertRaisesRegex(ValueError, "at most 25"):
            add_ticket_category(self.db_path, 44, "Overflow")

    def test_claim_transcript_close_rating_and_search(self) -> None:
        add_ticket_category(self.db_path, 44, "Account")
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute("UPDATE tickets SET category='Account' WHERE ticket_id=1")
            conn.commit()
        finally:
            conn.close()
        claim_ticket(self.db_path, 44, 1, None, "Dashboard staff")
        self.assertEqual(find_ticket_by_id(self.db_path, 44, 1)["claimed_by_name"], "Dashboard staff")
        with self.assertRaisesRegex(ValueError, "already claimed"):
            claim_ticket(self.db_path, 44, 1, 123, "Supporter")
        self.assertEqual(len(list_tickets(self.db_path, 44, search="sign in", category="Account")), 1)
        self.assertEqual(list_tickets(self.db_path, 44, search="%"), [])

        transcript = "[2026-02-01 10:00 UTC] Member: Please help"
        save_ticket_transcript(self.db_path, 1, transcript)
        self.assertEqual(get_ticket_transcript(self.db_path, 1), transcript)
        mark_ticket_closed(self.db_path, 44, 1, 99)
        self.assertFalse(set_ticket_rating(self.db_path, 44, 1, 56, 5))
        self.assertTrue(set_ticket_rating(self.db_path, 44, 1, 55, 5, "Helpful"))
        self.assertFalse(set_ticket_rating(self.db_path, 44, 1, 55, 4))

    def test_release_requires_open_ticket(self) -> None:
        claim_ticket(self.db_path, 44, 1, 55, "Supporter")
        release_ticket(self.db_path, 44, 1)
        self.assertIsNone(find_ticket_by_id(self.db_path, 44, 1)["claimed_by_name"])
        mark_ticket_closed(self.db_path, 44, 1, 55)
        with self.assertRaisesRegex(ValueError, "Only open tickets"):
            release_ticket(self.db_path, 44, 1)


if __name__ == "__main__":
    unittest.main()
