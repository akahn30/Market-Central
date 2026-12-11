# Setup

## Discord application

1. Open the Discord Developer Portal and select Market Central.
2. Keep the bot token private.
3. Under Installation, configure Guild Install and include bot plus applications.commands scopes.
4. Do not enable Server Members Intent until you are ready to turn on automatic welcome messages.

## Bot permissions

Do not grant Administrator. The bot needs the permissions required by the enabled features: View Channels, Send Messages, Embed Links, Read Message History, Attach Files, Manage Channels, Manage Webhooks, Manage Messages and Moderate Members. Grant permissions to the Market Central bot only, not a shared role used by unrelated bots. The bot's highest role must be above any member it will timeout. Support staff roles need only the permissions required to view and respond in private support channels.

## Local setup

Use Python 3.12:

    py -3.12 -m venv .venv
    .\\.venv\\Scripts\\Activate.ps1
    python -m pip install -r requirements.txt
    Copy-Item .env.example .env
    python bot.py

Set DISCORD_BOT_TOKEN in .env. Never commit .env.

## Railway

The worker starts with `python bot.py`. DISCORD_BOT_TOKEN is stored as a Railway secret. DATABASE_PATH must be `/app/data/market_central.sqlite3` and the persistent volume is mounted at `/app/data`. Do not detach or delete that volume unless you intend to remove ticket and configuration data.

## Server setup

Invite Market Central with the permissions listed above. Run `/setup` in the target server. The bot creates #welcome, #open-a-ticket, a private SUPPORT category and #ticket-logs. You can optionally select a staff role that should see tickets and logs. Use `/tickets setup` later to refresh or move the panel.

## Marketplace setup

1. Give the Market Central bot View Channel, Send Messages and Embed Links in the intended listing channel.
2. Run `/market configure` and select that channel.
3. Sellers run `/seller register` before creating a listing.
4. Members browse with `/listing browse`; sellers manage their listings with `/listing edit`, `/listing close` and `/listing mark-sold`.
5. The buyer must run `/listing confirm-sale` before the sale counts as completed or a seller review can be left.
6. Staff use `/market reports`, `/market report-review`, and `/seller verify` for human review.

Marketplace behavior and boundaries are documented in [MARKETPLACE_V2.md](MARKETPLACE_V2.md). The current foundation does not process payments or guarantee trades.

## Automatic welcome-on-join

1. Open the Discord Developer Portal, select the bot, then open Bot.
2. Under Privileged Gateway Intents, enable Server Members Intent and save.
3. Set `ENABLE_MEMBER_INTENT=true` in Railway Variables.
4. Redeploy the Market Central worker.

The bot leaves this intent off by default. Tickets and marketplace features do not require it.

## Verify

Test `/ping`, `/about`, `/welcome test`, seller registration, listing create/browse/edit/favorite/report, buyer sale confirmation and review, report review, and ticket creation/closure. Confirm transcripts appear in the private ticket log channel. Confirm private ticket permissions before removing any existing ticket bot.
