"""Minimal Market Central Discord bot starter."""

from __future__ import annotations

import logging
import os

import discord
from discord import app_commands
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("market_central")

TOKEN = os.getenv("DISCORD_BOT_TOKEN", "").strip()
GUILD_ID_RAW = os.getenv("DISCORD_GUILD_ID", "").strip()

intents = discord.Intents.default()
client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)


@tree.command(name="ping", description="Check whether Market Central is responding.")
async def ping(interaction: discord.Interaction) -> None:
    """Return the bot's current gateway latency."""
    latency_ms = round(client.latency * 1000)
    await interaction.response.send_message(
        f"🏓 Pong! Market Central is responding. Gateway latency: {latency_ms} ms.",
        ephemeral=True,
    )


@tree.command(name="about", description="Show information about Market Central.")
async def about(interaction: discord.Interaction) -> None:
    """Display a short introduction to the bot."""
    embed = discord.Embed(
        title="Market Central",
        description=(
            "The Market Central Discord bot is online. "
            "More community features will be added as they are implemented and tested."
        ),
        color=discord.Color.blurple(),
    )
    embed.set_footer(text="Market Central")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@client.event
async def on_ready() -> None:
    """Register application commands and report the connected bot."""
    if client.user is None:
        logger.warning("Connected without a resolved bot user.")
        return

    try:
        if GUILD_ID_RAW:
            guild = discord.Object(id=int(GUILD_ID_RAW))
            tree.copy_global_to(guild=guild)
            synced = await tree.sync(guild=guild)
            logger.info("Synced %d command(s) to development guild %s.", len(synced), GUILD_ID_RAW)
        else:
            synced = await tree.sync()
            logger.info("Synced %d global command(s).", len(synced))
    except ValueError:
        logger.exception("DISCORD_GUILD_ID must be a numeric Discord server ID.")
    except discord.DiscordException:
        logger.exception("Could not sync application commands.")

    logger.info("Logged in as %s (ID: %s).", client.user, client.user.id)


def main() -> None:
    """Validate configuration and start the Discord gateway client."""
    if not TOKEN or TOKEN == "replace_with_your_bot_token":
        raise SystemExit(
            "DISCORD_BOT_TOKEN is missing. Copy .env.example to .env and add your bot token."
        )

    try:
        if GUILD_ID_RAW:
            int(GUILD_ID_RAW)
    except ValueError as exc:
        raise SystemExit("DISCORD_GUILD_ID must be a numeric Discord server ID.") from exc

    client.run(TOKEN, log_handler=None)


if __name__ == "__main__":
    main()
