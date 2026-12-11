from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

from audit_service import init_audit_schema
from community_features import init_community_db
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


class ManagementServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "management.sqlite3"
        init_management_schema(self.db_path)
        init_community_db(self.db_path)
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS guild_config(
                    guild_id INTEGER PRIMARY KEY,
                    welcome_channel_id INTEGER,
                    welcome_message TEXT,
                    staff_role_id INTEGER
                )
            """)
            init_audit_schema(conn)
            conn.commit()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_scheduled_actions_are_due_once_and_reject_naive_times(self) -> None:
        run_at = datetime.now(UTC) + timedelta(minutes=5)
        action_id = create_scheduled_action(
            self.db_path, 44, 66, "announcement", "Update", "Hello", run_at,
        )
        self.assertEqual(list_scheduled_actions(self.db_path, 44)[0]["action_id"], action_id)
        self.assertEqual(due_scheduled_actions(self.db_path, run_at + timedelta(seconds=1))[0][
            "action_id"
        ], action_id)
        with self.assertRaisesRegex(ValueError, "timezone"):
            create_scheduled_action(
                self.db_path, 44, 66, "reminder", "", "Hello",
                datetime.now() + timedelta(minutes=5),
            )
        finish_scheduled_action(self.db_path, action_id, "sent")
        self.assertEqual(list_scheduled_actions(self.db_path, 44)[0]["status"], "sent")
        self.assertEqual(due_scheduled_actions(self.db_path, run_at + timedelta(days=1)), [])
        pending_id = create_scheduled_action(
            self.db_path, 44, 66, "reminder", "", "Soon", run_at,
        )
        self.assertTrue(cancel_scheduled_action(self.db_path, 44, pending_id))
        self.assertFalse(cancel_scheduled_action(self.db_path, 44, pending_id))

    def test_automation_rules_are_guild_scoped_and_removable(self) -> None:
        automation_id = create_automation(
            self.db_path, 44, 66, "member_join", "Welcome {member} to {server}!",
        )
        for _ in range(9):
            create_automation(self.db_path, 44, 66, "member_join", "Welcome!")
        self.assertEqual(len(automations_for_trigger(self.db_path, 44, "member_join")), 10)
        self.assertEqual(list_automations(self.db_path, 45), [])
        with self.assertRaisesRegex(ValueError, "10 automations"):
            create_automation(self.db_path, 44, 66, "member_join", "One more")
        self.assertTrue(remove_automation(self.db_path, 44, automation_id))
        self.assertFalse(remove_automation(self.db_path, 44, automation_id))

    def test_configuration_backup_restores_only_selected_bot_settings(self) -> None:
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(
                "INSERT INTO guild_config("
                "guild_id,welcome_channel_id,welcome_message,staff_role_id) "
                "VALUES(44,66,'Welcome!',77)"
            )
            conn.execute(
                "INSERT INTO community_config(guild_id,levels_enabled,voice_user_limit) "
                "VALUES(44,1,4)"
            )
            conn.execute(
                "INSERT INTO audit_log_config(guild_id,retention_days) VALUES(44,30)"
            )
            conn.execute(
                "INSERT INTO audit_log_channels(guild_id,event_type,channel_id) "
                "VALUES(44,'member_join',66)"
            )
            conn.execute(
                "INSERT INTO audit_logs(guild_id,event_type,detail,created_at) "
                "VALUES(44,'message_delete','private log data','2026-01-01')"
            )
            conn.commit()
        backup = export_guild_configuration(self.db_path, 44)
        backup_value = json.loads(backup)
        self.assertEqual(backup_value["format"], "market-central-config")
        self.assertNotIn("audit_logs", backup_value["tables"])
        self.assertNotIn("private log data", backup)

        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute(
                "UPDATE guild_config SET welcome_message='Changed' WHERE guild_id=44"
            )
            conn.execute(
                "UPDATE community_config SET voice_user_limit=9 WHERE guild_id=44"
            )
            conn.commit()
        restore_guild_configuration(self.db_path, 44, backup)
        with closing(sqlite3.connect(self.db_path)) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT welcome_message FROM guild_config WHERE guild_id=44"
                ).fetchone()[0],
                "Welcome!",
            )
            self.assertEqual(
                conn.execute(
                    "SELECT voice_user_limit FROM community_config WHERE guild_id=44"
                ).fetchone()[0],
                4,
            )
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM audit_logs WHERE guild_id=44").fetchone()[0],
                1,
            )

    def test_configuration_restore_is_bound_to_matching_guild_and_valid_format(self) -> None:
        backup = export_guild_configuration(self.db_path, 44)
        with self.assertRaisesRegex(ValueError, "selected server"):
            restore_guild_configuration(self.db_path, 45, backup)
        with self.assertRaisesRegex(ValueError, "valid JSON"):
            restore_guild_configuration(self.db_path, 44, "not json")
        with self.assertRaisesRegex(ValueError, "16 KB"):
            restore_guild_configuration(self.db_path, 44, " " * 16_001)
        invalid_row = json.loads(backup)
        invalid_row["tables"] = {"guild_config": [{}]}
        with self.assertRaisesRegex(ValueError, "empty configuration"):
            restore_guild_configuration(self.db_path, 44, json.dumps(invalid_row))


if __name__ == "__main__":
    unittest.main()
