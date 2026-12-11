from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from audit_service import (
    get_audit_analytics,
    get_audit_channel,
    get_audit_export,
    get_audit_logs,
    get_audit_settings,
    init_audit_schema,
    mark_weekly_summary_sent,
    record_audit_event,
    record_message_activity,
    save_audit_settings,
)


class AuditServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "audit.sqlite3"
        with closing(sqlite3.connect(self.db_path)) as conn:
            init_audit_schema(conn)
            conn.execute(
                "CREATE TABLE community_invites("
                "guild_id INTEGER,inviter_id INTEGER,joined_id INTEGER)"
            )
            conn.commit()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_event_settings_retention_and_export_are_persisted(self) -> None:
        now = datetime.now(UTC)
        save_audit_settings(
            self.db_path, 44, 7,
            {"message_edit": 66}, 67, now,
        )
        self.assertEqual(get_audit_channel(self.db_path, 44, "message_edit"), 66)
        self.assertEqual(get_audit_settings(self.db_path, 44)["retention_days"], 7)
        self.assertEqual(get_audit_settings(self.db_path, 44)["weekly_channel_id"], "67")

        record_audit_event(
            self.db_path, 44, "message_delete", "Removed message", subject_id=55,
            created_at=now - timedelta(days=8),
        )
        record_audit_event(
            self.db_path, 44, "message_edit", "Updated message", subject_id=56,
            created_at=now,
        )
        record_message_activity(self.db_path, 44, now - timedelta(days=8))
        record_message_activity(self.db_path, 44, now)
        logs = get_audit_logs(self.db_path, 44)
        self.assertEqual([row["detail"] for row in logs], ["Updated message"])
        self.assertEqual([row["detail"] for row in get_audit_export(self.db_path, 44)],
                         ["Updated message"])
        with closing(sqlite3.connect(self.db_path)) as conn:
            retained_hours = conn.execute(
                "SELECT COUNT(*) FROM audit_message_activity WHERE guild_id=44",
            ).fetchone()[0]
        self.assertEqual(retained_hours, 1)

    def test_analytics_compare_periods_and_rank_attributed_inviters(self) -> None:
        now = datetime.now(UTC)
        week_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        week_start -= timedelta(days=week_start.weekday())
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        previous_month = (month_start - timedelta(days=1)).replace(day=15)
        previous_week_event = week_start - timedelta(days=1)
        events = [
            ("message_edit", now - timedelta(hours=2)),
            ("member_join", now - timedelta(hours=1)),
            ("voice", previous_week_event),
            ("role_change", previous_month),
        ]
        for event_type, created_at in events:
            record_audit_event(
                self.db_path, 44, event_type, event_type, created_at=created_at,
            )
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.executemany(
                "INSERT INTO community_invites(guild_id,inviter_id,joined_id) VALUES(44,?,?)",
                [(55, 101), (55, 102), (56, 103)],
            )
            conn.commit()

        guild = SimpleNamespace(
            get_member=lambda user_id: SimpleNamespace(
                display_name={55: "First inviter", 56: "Second inviter"}[user_id],
            ),
        )
        analytics = get_audit_analytics(self.db_path, 44, guild, now)
        self.assertEqual(analytics["week_over_week"], {
            "current": 2, "previous": 1, "change_percent": 100.0,
        })
        self.assertEqual(analytics["last_full_week"], 1)
        self.assertEqual(analytics["week_before_last"], 0)
        expected_month_current = 2 + int(month_start <= previous_week_event < now)
        expected_month_previous = 1 + int(previous_month <= previous_week_event < month_start)
        expected_month_change = round(
            (expected_month_current - expected_month_previous) / expected_month_previous * 100,
            1,
        )
        self.assertEqual(analytics["month_over_month"], {
            "current": expected_month_current,
            "previous": expected_month_previous,
            "change_percent": expected_month_change,
        })
        self.assertGreaterEqual(analytics["heatmap"][(now - timedelta(hours=2)).hour], 1)
        self.assertGreaterEqual(analytics["heatmap"][(now - timedelta(hours=1)).hour], 1)
        self.assertEqual(analytics["top_inviters"], [
            {"user_id": "55", "name": "First inviter", "invites": 2},
            {"user_id": "56", "name": "Second inviter", "invites": 1},
        ])

    def test_invalid_event_type_and_retention_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "supported event type"):
            record_audit_event(self.db_path, 44, "unknown", "Invalid event")
        with self.assertRaisesRegex(ValueError, "retention period"):
            save_audit_settings(self.db_path, 44, 14, {}, None)

    def test_weekly_summary_marker_is_persisted(self) -> None:
        mark_weekly_summary_sent(self.db_path, 44, "2026-W11")
        self.assertEqual(
            get_audit_settings(self.db_path, 44)["last_summary_week"], "2026-W11",
        )

    def test_message_analytics_store_hourly_counts_without_message_content(self) -> None:
        now = datetime.now(UTC).replace(minute=35, second=0, microsecond=0)
        record_message_activity(self.db_path, 44, now - timedelta(minutes=20))
        record_message_activity(self.db_path, 44, now - timedelta(minutes=10))

        analytics = get_audit_analytics(self.db_path, 44, None, now)
        self.assertEqual(analytics["week_over_week"]["current"], 2)
        self.assertEqual(analytics["month_over_month"]["current"], 2)
        self.assertEqual(analytics["heatmap"][now.hour], 2)
        with closing(sqlite3.connect(self.db_path)) as conn:
            columns = {row[1] for row in conn.execute(
                "PRAGMA table_info(audit_message_activity)",
            )}
        self.assertEqual(columns, {"guild_id", "hour_start", "message_count"})


if __name__ == "__main__":
    unittest.main()
