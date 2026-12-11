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

## Private web panel

1. Set a unique `PANEL_PASSWORD` with at least 14 characters in `.env` or the host's secret store. The panel remains disabled if the password is blank.
2. Keep the default `PANEL_HOST=127.0.0.1` for local use, then open `http://127.0.0.1:8080`.
3. If it must be reachable over the internet, bind with `PANEL_HOST=0.0.0.0`, use the host's HTTPS reverse proxy/domain, and restrict access at the network layer. The panel rejects requests unless the proxy marks them `X-Forwarded-Proto: https`; ensure the trusted proxy overwrites this header and the listener is not directly reachable. Never expose the panel over plain HTTP.
4. To view message text, enable `ENABLE_MESSAGE_CONTENT_INTENT=true` and the matching privileged intent in the Discord Developer Portal. This also enables the bot's existing XP and repeated-message features.

The panel shows messages from server channels the bot can access, including private support channels. Live chat keeps the latest 200 messages in memory and clears them when the bot stops. The searchable archive separately retains at most 10,000 messages for 30 days in SQLite; message text is archived only when Message Content Intent is enabled, and attachment filenames/Discord links are stored without copying the files. Anyone with the panel password can search this archive, so enable the intent only when appropriate for your server and protect the database. Its Tickets page supports ticket search, ownership, channel/member actions, canned replies, closure, and saved transcript viewing. Ticket transcripts are archived in SQLite before a ticket is closed and are also sent to the configured private log channel when possible. Panel-authored channel posts use a branded embed when supported and disable mentions. Discord permissions still apply. It does not expose moderation actions, credentials, or remote process/restart controls.

The panel has a setup guide, in-app keyboard shortcuts (`/` focuses archive search, `?` opens help, and `g` then `h` returns to Overview), and bulk ticket selection for claiming or releasing up to 25 open tickets at a time. Bulk actions ask for confirmation; Discord permissions still apply. Undo is available for five minutes after a panel message or announcement is posted and after a ticket is claimed. Undo deletes the bot's posted message or releases the claim, subject to Discord permissions.

AI summaries, announcement drafts, and auto-translation are optional and disabled unless all three provider settings are configured: `AI_API_URL`, `AI_API_KEY`, and `AI_MODEL`. The endpoint must use HTTPS; HTTP is accepted only for localhost development. The panel makes OpenAI-compatible chat-completions requests without an additional package. There is no built-in provider or default service. When enabled, selected archive text is sent to that provider only when a user requests a summary or announcement draft, or explicitly turns on auto-translation. Auto-translation processes up to 10 visible results at a time. Review generated content before publishing and follow your provider's privacy terms.

The **Server management** page can create text channels and roles, apply or remove one role for up to 25 selected cached members, schedule or cancel an announcement/reminder, and configure up to 10 member-join message automations using `{member}` and `{server}` placeholders. At most 100 posts may be pending per server. Bulk role changes require confirmation and the bot's Manage Roles permission and role hierarchy; member lists are limited to the first 200 cached members. Scheduled messages are delivered by the bot while it is online; failed posts are marked failed rather than retried. Bot name and activity status are editable; avatar changes are not supported. The health score is a basic readiness/permissions indicator, not a Discord security audit.

Configuration backups contain only selected Market Central settings from `guild_config`, `community_config`, `audit_log_config`, and `audit_log_channels`. Restore merges those stored settings for the selected guild. It does not include scheduled actions, automations, logs, tickets, marketplace records, members, messages, channels, roles, emojis/stickers, or other Discord server data, and it does not recreate Discord objects. Treat the exported JSON as sensitive configuration. Channel/role editing or deletion, member pruning, voice controls, emoji/sticker management, arbitrary automation triggers/actions, and server-wide settings are not available in this panel.

The **Logs & analytics** page retains server event records in SQLite. Select a destination channel for message edits/deletions, member joins/leaves, voice activity, role changes, and bans/unbans; events with no destination remain visible in the dashboard. Message log entries may contain up to 700 characters from each side of an edit or 1,400 characters from a deleted message. Set retention to 7, 30, 90, or 365 days and export retained records as CSV. For analytics, the bot stores hourly message counts without message content, then compares total activity week over week and month over month and shows activity by hour for the last 30 days (UTC). Invite rankings use invite-attributed joins. Join/leave events require the existing Server Members Intent setting; invite rankings require the bot's existing invite attribution to be able to read invites. Select a weekly summary channel to receive one automated report each Monday at 09:00 UTC.

## Railway

The worker starts with `python bot.py`. DISCORD_BOT_TOKEN is stored as a Railway secret. DATABASE_PATH must be `/app/data/market_central.sqlite3` and the persistent volume is mounted at `/app/data`. Do not detach or delete that volume unless you intend to remove ticket and configuration data.

The same Railway service serves both the Discord bot and its password-protected website. Set `PANEL_PASSWORD` as a Railway secret; the app automatically binds to `0.0.0.0` and listens on Railway's injected `PORT` (do not set `PANEL_HOST` or `PANEL_PORT`). In the service's **Settings → Networking**, generate a Railway domain. Open that HTTPS domain to reach the sign-in page. Railway terminates HTTPS and forwards requests to the service; the panel requires the `X-Forwarded-Proto: https` header. Keep the service's assigned port private and do not expose a separate plain-HTTP route.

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

Test `/ping`, `/about`, `/welcome test`, seller registration, listing create/browse/edit/favorite/report, buyer sale confirmation and review, report review, and ticket creation/closure. Configure ticket categories, then verify category selection, ticket claiming, member access, replies, channel renaming, saved transcript viewing, and the post-close rating. Confirm transcripts appear in the private ticket log channel and remain available in the dashboard. Confirm private ticket permissions before removing any existing ticket bot.
