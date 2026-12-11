# Setup

## Discord application

1. Open the Discord Developer Portal and select Market Central.
2. Keep the bot token private.
3. Under Installation, configure Guild Install and include bot plus applications.commands scopes.
4. Do not enable Server Members Intent until you are ready to turn on automatic welcome messages.

## Bot permissions

Do not grant Administrator. The bot needs Manage Channels, View Channels, Send Messages, Embed Links, Read Message History, Attach Files, Manage Webhooks, Manage Messages and Moderate Members. The bot's highest role must be above any member it will timeout. The optional support role needs no administrator permissions.

## Local setup

Use Python 3.12:

    py -3.12 -m venv .venv
    .\.venv\Scripts\Activate.ps1
    python -m pip install -r requirements.txt
    Copy-Item .env.example .env
    python bot.py

Set DISCORD_BOT_TOKEN in .env. Never commit .env.

## Railway

The worker starts with python bot.py. DISCORD_BOT_TOKEN is stored as a Railway secret. DATABASE_PATH must be /app/data/market_central.sqlite3 and the persistent volume is mounted at /app/data. Do not detach or delete that volume unless you intend to remove ticket and configuration data.

## Server setup

Invite Market Central with the permissions listed above. Run /setup in the target server. The bot creates #welcome, #open-a-ticket, a private SUPPORT category and #ticket-logs. You can optionally select a staff role that should see tickets and logs. Use /tickets setup later to refresh or move the panel.

## Automatic welcome-on-join

1. Open the Discord Developer Portal, select the bot, then open Bot.
2. Under Privileged Gateway Intents, enable Server Members Intent and save.
3. Set ENABLE_MEMBER_INTENT=true in Railway Variables.
4. Redeploy the Market Central worker.

The bot leaves this intent off by default. Tickets, webhooks, announcements and moderation do not require it.

## Verify

Test /ping, run /setup, run /welcome test, open and close a test ticket, confirm a transcript appears in the private ticket-logs channel, and run /webhooks create in a test channel.
