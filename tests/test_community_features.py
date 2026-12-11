from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import discord
from discord import app_commands

from community_features import (
    add_community_event,
    add_warning,
    birthdays_due,
    claim_economy_daily,
    claim_daily_checkin,
    clear_birthday,
    clear_warnings,
    due_community_events,
    economy_balance,
    get_community_template,
    get_config,
    init_community_db,
    level_for_xp,
    list_community_events,
    list_community_templates,
    list_warnings,
    mark_birthday_announced,
    play_coinflip,
    register_community_features,
    remove_community_event,
    save_community_template,
    set_birthday,
    set_sticky_message,
    valid_discord_invite,
    xp_required_for_level,
)


class CommunityFeatureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "community.sqlite3"
        init_community_db(self.db_path)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_level_curve(self) -> None:
        self.assertEqual(xp_required_for_level(0), 0)
        self.assertEqual(level_for_xp(0), 0)
        self.assertEqual(level_for_xp(xp_required_for_level(1) - 1), 0)
        self.assertEqual(level_for_xp(xp_required_for_level(1)), 1)
        self.assertEqual(level_for_xp(xp_required_for_level(5)), 5)

    def test_daily_checkin_is_once_per_day_and_rewards_streaks(self) -> None:
        first = claim_daily_checkin(self.db_path, 10, 20, date(2026, 12, 1))
        duplicate = claim_daily_checkin(self.db_path, 10, 20, date(2026, 12, 1))
        consecutive = claim_daily_checkin(self.db_path, 10, 20, date(2026, 12, 2))
        after_gap = claim_daily_checkin(self.db_path, 10, 20, date(2026, 12, 4))

        self.assertEqual(first, {
            "claimed": True, "streak": 1, "xp_awarded": 25, "total_xp": 25,
        })
        self.assertEqual(duplicate, {
            "claimed": False, "streak": 1, "xp_awarded": 0, "total_xp": 25,
        })
        self.assertEqual(consecutive, {
            "claimed": True, "streak": 2, "xp_awarded": 30, "total_xp": 55,
        })
        self.assertEqual(after_gap, {
            "claimed": True, "streak": 1, "xp_awarded": 25, "total_xp": 80,
        })
        for day in range(1, 10):
            capped_reward = claim_daily_checkin(
                self.db_path, 10, 20, date(2026, 12, 4) + timedelta(days=day),
            )
        self.assertEqual(capped_reward["streak"], 10)
        self.assertEqual(capped_reward["xp_awarded"], 60)

    def test_invite_validation(self) -> None:
        self.assertTrue(valid_discord_invite("https://discord.gg/example"))
        self.assertTrue(valid_discord_invite("https://discord.com/invite/example-code"))
        self.assertFalse(valid_discord_invite("javascript:alert(1)"))
        self.assertFalse(valid_discord_invite("https://not-discord.example/invite/foo"))

    def test_warning_lifecycle(self) -> None:
        first = add_warning(self.db_path, 10, 20, 30, "First warning")
        second = add_warning(self.db_path, 10, 20, 31, "Second warning")
        self.assertGreater(second, first)
        self.assertEqual(len(list_warnings(self.db_path, 10, 20)), 2)
        self.assertEqual(clear_warnings(self.db_path, 10, 20), 2)
        self.assertEqual(list_warnings(self.db_path, 10, 20), [])

    def test_database_initialization_is_idempotent(self) -> None:
        init_community_db(self.db_path)
        init_community_db(self.db_path)

    def test_database_initialization_migrates_onboarding_settings(self) -> None:
        legacy_path = Path(self.temp_dir.name) / "legacy.sqlite3"
        conn = sqlite3.connect(legacy_path)
        try:
            conn.execute("CREATE TABLE community_config(guild_id INTEGER PRIMARY KEY)")
            conn.execute("INSERT INTO community_config(guild_id) VALUES(123)")
        finally:
            conn.close()

        init_community_db(legacy_path)

        settings = get_config(legacy_path, 123)
        self.assertIn("onboarding_role_id", settings)
        self.assertIn("intro_channel_id", settings)
        self.assertIsNone(settings["onboarding_role_id"])
        self.assertIsNone(settings["intro_channel_id"])
        self.assertIn("starboard_channel_id", settings)
        self.assertEqual(settings["starboard_threshold"], 3)

    def test_birthdays_are_opt_in_and_announced_once_per_year(self) -> None:
        set_birthday(self.db_path, 10, 20, 2, 29)
        self.assertEqual(birthdays_due(self.db_path, 10, date(2028, 2, 29)), [20])
        mark_birthday_announced(self.db_path, 10, 20, 2028)
        self.assertEqual(birthdays_due(self.db_path, 10, date(2028, 2, 29)), [])
        self.assertTrue(clear_birthday(self.db_path, 10, 20))
        self.assertFalse(clear_birthday(self.db_path, 10, 20))
        with self.assertRaises(ValueError):
            set_birthday(self.db_path, 10, 20, 2, 30)

    def test_event_reminders_require_timezone_and_only_return_near_start(self) -> None:
        now = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
        event_id = add_community_event(
            self.db_path, 10, 20, 30, "Town hall",
            now + timedelta(minutes=8), now,
        )
        self.assertEqual(len(due_community_events(self.db_path, now)), 1)
        self.assertEqual(len(list_community_events(self.db_path, 10, now)), 1)
        self.assertEqual(
            list_community_events(self.db_path, 10, now + timedelta(minutes=9)),
            [],
        )
        self.assertEqual(
            due_community_events(self.db_path, now - timedelta(minutes=30)),
            [],
        )
        with self.assertRaises(ValueError):
            add_community_event(
                self.db_path, 10, 20, 30, "No timezone",
                datetime(2026, 12, 1, 13), now,
            )
        with self.assertRaises(ValueError):
            add_community_event(
                self.db_path, 10, 20, 30, "Past event",
                now - timedelta(minutes=1), now,
            )
        self.assertTrue(remove_community_event(self.db_path, 10, event_id))
        self.assertFalse(remove_community_event(self.db_path, 10, event_id))

    def test_economy_daily_and_coinflip_keep_balances_nonnegative(self) -> None:
        day = date(2026, 12, 1)
        self.assertEqual(claim_economy_daily(self.db_path, 10, 20, day), {
            "claimed": True, "coins": 100, "reward": 100,
        })
        self.assertEqual(claim_economy_daily(self.db_path, 10, 20, day), {
            "claimed": False, "coins": 100, "reward": 0,
        })
        self.assertEqual(play_coinflip(self.db_path, 10, 20, 40, "heads", True), {
            "won": True, "coins": 140,
        })
        self.assertEqual(play_coinflip(self.db_path, 10, 20, 40, "tails", False), {
            "won": False, "coins": 100,
        })
        self.assertEqual(economy_balance(self.db_path, 10, 20), 100)
        with self.assertRaises(ValueError):
            play_coinflip(self.db_path, 10, 20, 101, "heads", True)

    def test_template_and_sticky_settings_persist(self) -> None:
        save_community_template(
            self.db_path, 10, "rules", "house rules", "Community rules", "Be kind.",
        )
        self.assertEqual(get_community_template(self.db_path, 10, "HOUSE RULES")["body"], "Be kind.")
        self.assertEqual(list_community_templates(self.db_path, 10)[0]["kind"], "rules")
        set_sticky_message(self.db_path, 10, 30, "Read the rules.")
        conn = sqlite3.connect(self.db_path)
        try:
            row = conn.execute(
                "SELECT guild_id,content FROM community_sticky WHERE channel_id=30"
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(row, (10, "Read the rules."))

    def test_feature_commands_serialize(self) -> None:
        client = discord.Client(intents=discord.Intents.none())
        tree = app_commands.CommandTree(client)
        # Match production: the core bot registers moderation first, then community
        # features extend that same group with additional subcommands.
        tree.add_command(app_commands.Group(
            name="moderation", description="Basic server moderation."
        ))
        register_community_features(
            client, tree, self.db_path, "Market Central",
            lambda title, description="", color=discord.Color.blurple(): discord.Embed(
                title=title, description=description, color=color
            ),
            discord.Color.green(), discord.Color.blurple(), discord.Color.red(),
        )
        names = {command.name for command in tree.get_commands()}
        self.assertTrue({
            "levels", "daily", "moderation", "referrals", "voice", "roles",
            "partners", "directory", "community", "community-status",
            "birthdays", "events", "economy", "templates",
        }.issubset(names))
        community_group = tree.get_command("community")
        self.assertIsInstance(community_group, app_commands.Group)
        self.assertTrue({
            "starboard", "sticky-set", "sticky-remove", "auto-thread",
        }.issubset({command.name for command in community_group.commands}))
        for command in tree.get_commands():
            command.to_dict(tree)
        client._connection = None


if __name__ == "__main__":
    unittest.main()
