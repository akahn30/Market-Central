from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import discord
from discord import app_commands

from marketplace_discord import register_marketplace_commands


class MarketplaceCommandRegistrationTests(unittest.TestCase):
    def test_marketplace_groups_build_valid_discord_command_payloads(self) -> None:
        client = discord.Client(intents=discord.Intents.none())
        tree = app_commands.CommandTree(client)

        def make_embed(title: str, description: str = "", color: discord.Color = discord.Color.blurple()) -> discord.Embed:
            return discord.Embed(title=title, description=description, color=color)

        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "marketplace.sqlite3"
            register_marketplace_commands(
                tree,
                client,
                database_path,
                "Market Central",
                make_embed,
                discord.Color.green(),
                discord.Color.blurple(),
            )

            self.assertTrue(callable(getattr(client, "_marketplace_update_listing", None)))
            roots = tree.get_commands()
            root_names = {command.name for command in roots}
            self.assertEqual(root_names, {"market", "seller", "listing"})
            self.assertEqual(len(root_names), len(roots), "Root command names must be unique")

            payloads = [command.to_dict(tree) for command in roots]
            self.assertEqual({payload["name"] for payload in payloads}, root_names)
            for payload in payloads:
                self.assertEqual(payload["type"], 1)
                self.assertTrue(payload["description"])
                self.assertLessEqual(len(payload.get("options", [])), 25)

            listing = next(command for command in roots if command.name == "listing")
            listing_names = {command.name for command in listing.commands}
            self.assertTrue({"create", "browse", "view", "edit", "close", "mark-sold", "confirm-sale", "favorite", "favorites", "report"}.issubset(listing_names))

        client._connection = None


if __name__ == "__main__":
    unittest.main()
