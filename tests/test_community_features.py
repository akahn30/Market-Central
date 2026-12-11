from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import discord
from discord import app_commands

from community_features import (
    add_warning,
    claim_daily_checkin,
    clear_warnings,
    get_config,
    init_community_db,
    level_for_xp,
    list_warnings,
    register_community_features,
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
        }.issubset(names))
        for command in tree.get_commands():
            command.to_dict(tree)
        client._connection = None


if __name__ == "__main__":
    unittest.main()
