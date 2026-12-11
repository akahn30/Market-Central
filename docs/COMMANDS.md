# Market Central commands

## Core, welcome and support
- `/ping`, `/about` - Health and bot information.
- `/setup [staff_role]` - Create or refresh the welcome channel and ticket system.
- `/welcome setup channel [message]`, `/welcome test`, `/welcome disable` - Configure and preview welcome cards.
- `/tickets setup [panel_channel] [log_channel] [staff_role]` - Create or refresh the private ticket panel and transcript channel.
- `/tickets category-add name`, `/tickets category-remove name`, `/tickets categories` - Manage the choices shown when opening a ticket.
- `/tickets close` - Archive the transcript to the database and private logs, close the channel, and ask the opener to rate support.
- The web panel's **Tickets** page can search and filter tickets, claim or release them, rename channels, add or remove members, send canned replies, close tickets, and view saved transcripts.

## Marketplace
- `/market configure channel`, `/market stats`, `/market reports`, `/market report-review`.
- `/seller register bio`, `/seller profile [member]`, `/seller apply`, `/seller verify member decision [note]`, `/seller reviews [member]`, `/seller review member listing_id rating comment`.
- `/listing create`, `/listing browse`, `/listing view listing_id`, `/listing edit listing_id`, `/listing close listing_id`, `/listing favorite listing_id`, `/listing favorites`, `/listing report listing_id reason [details]`, `/listing mark-sold listing_id buyer`, `/listing confirm-sale listing_id`.

## Community and leveling (Arcane replacement)
- `/community setup member_role [intro_channel]` - Post a persistent onboarding panel in the current channel. The button assigns the configured safe member role; optionally direct new members to an introductions channel.
- `/levels setup channel` - Enable XP and choose the level-up announcement channel.
- `/levels disable` - Stop XP collection without deleting existing progress.
- `/levels profile [member]`, `/levels leaderboard`.
- `/levels reward level role`, `/levels rewards` - Configure safe role rewards.
- Messages earn 5-15 XP, with a 60-second per-member cooldown.
- `/daily` - Claim 25 XP once per UTC day; consecutive check-ins add 5 XP per day, up to a 60 XP daily reward. Leveling must be enabled.

## Moderation (Carl-bot replacement)
- `/moderation purge amount`, `/moderation timeout member minutes [reason]`.
- `/moderation warn member reason`, `/moderation warnings member`, `/moderation clear-warnings member`.
- `/moderation kick member [reason]`, `/moderation ban member [reason] [delete_message_days]`.
- `/moderation set-log channel` - Configure the moderation log channel.
- `/moderation automod enabled` - Enable or disable the conservative repeated-identical-message flood guard. When enabled it removes repeated messages and applies a short timeout if allowed.

## Referrals (InviteManager replacement)
- `/referrals setup channel`, `/referrals profile [member]`, `/referrals leaderboard`.
- Invite attribution is best effort and requires Server Members Intent and Manage Server / invite access.

## Temporary voice (VoiceMaster replacement)
- `/voice setup trigger [category] [user_limit]` - Joining the trigger creates a private temporary room.
- `/voice allow member`, `/voice deny member`, `/voice rename name`, `/voice limit limit`.
- Empty temporary rooms are removed automatically.

## Self-assign roles
- `/roles allow role`, `/roles remove role`, `/roles menu [channel]`.
- Only staff-approved roles without Administrator, Manage Server, Manage Roles, Manage Channels, moderation, or webhook permissions may be offered.
- The onboarding role must also be a regular, non-managed role below Market Central's highest role.

## Partnerships and directory (Automator / in-server bump replacement)
- `/partners setup channel`, `/partners add name invite description`, `/partners remove name`, `/partners list`.
- Active partners rotate to the configured spotlight channel once per hour.
- `/directory setup channel`, `/directory publish invite description`, `/directory bump`.
- Directory bumps refresh the Market Central server listing inside this Discord server with a six-hour cooldown.

## Community features
- `/community starboard channel [threshold]` - Publish messages reaching the star threshold to a separate text channel.
- `/community sticky-set channel message`, `/community sticky-remove channel` - Repost one configured reminder after each member text message.
- `/community auto-thread channel enabled` - Create a discussion thread for each new text message in the selected channel. Market Central needs Create Public Threads and Send Messages in Threads there.
- Starboard posting needs View Channel, Read Message History, Send Messages, and Embed Links in the source and destination channels. Sticky messages need Send Messages and Manage Messages in their configured channel so the previous copy can be removed.
- `/birthdays setup channel`, `/birthdays set MM-DD`, `/birthdays clear` - Opt-in birthday announcements. Only month/day are stored; each member can remove their date at any time.
- `/events add title starts_at channel`, `/events list`, `/events remove event_id` - Schedule a one-time event and post its reminder about 10 minutes before start. `starts_at` must include an ISO-8601 timezone, for example `2026-12-20T18:30:00-05:00`.
- `/economy balance [member]`, `/economy daily`, `/economy coinflip wager choice` - Server-local virtual coins; daily claims award 100 coins and wagers are limited to 10,000. Coins have no cash value and cannot be transferred or purchased.
- `/templates save kind name title body`, `/templates list`, `/templates post name` - Store and publish `embed`, `welcome`, and `rules` templates. `{server}` and `{mention}` placeholders are supported; user mentions are not pinged automatically.
- `/voice ...` continues to provide private temporary voice rooms; `/partners ...` remains the partner/ad rotation manager.

Social alerts for Twitch, YouTube, X, or TikTok and music playback are not implemented. They require distinct provider API access/credentials or a supported audio backend; no unsupported integration is advertised as active.

## Webhooks and status
- `/webhooks create channel` - Create and test a branded webhook; its token is shown ephemerally and is not stored.
- `/announce channel title message` - Publish a branded announcement.
- `/community-status` - Show which features are configured.

## Required privileged intents
- Set `ENABLE_MEMBER_INTENT=true` in Railway and enable **Server Members Intent** in the Discord Developer Portal for real join welcomes and invite attribution.
- Set `ENABLE_MESSAGE_CONTENT_INTENT=true` in Railway and enable **Message Content Intent** in the Developer Portal for XP and repeated-message flood protection.
- Do not enable either environment variable until the matching Developer Portal intent is enabled. The bot's other slash commands still work without these intents.
