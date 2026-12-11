# Commands

| Command | Permission | Purpose |
| --- | --- | --- |
| /ping, /about | Everyone | Status and bot information |
| /setup | Manage Server | Creates welcome channel, ticket panel, private support category and ticket logs |
| /welcome setup | Manage Server | Sets welcome channel and custom message |
| /welcome test | Manage Server | Sends a welcome preview |
| /welcome disable | Manage Server | Disables automatic join messages |
| /tickets setup | Manage Channels | Creates or refreshes the ticket panel |
| /tickets close | Ticket opener or staff | Closes ticket, locks opener and sends transcript to private logs |
| /webhooks create | Manage Webhooks | Creates and tests a branded channel webhook; returns URL privately |
| /announce | Manage Server | Posts a branded announcement embed |
| /moderation purge | Manage Messages | Removes up to 100 non-pinned messages |
| /moderation timeout | Moderate Members | Times a member out for 1 to 40,320 minutes |

Tickets are private by default. The opener, bot and optional support role can view the ticket. One open ticket is allowed per member per server. Transcript logs deny @everyone view access and are available to the bot and configured staff role; server administrators can see them through Administrator.

Welcome templates support {mention}, {server} and {member_count}. Automatic join messages require Server Members Intent to be enabled in the Discord Developer Portal and ENABLE_MEMBER_INTENT=true in the host environment.

Webhook URLs are credentials. The webhook command returns the URL only in an ephemeral response and the bot does not store it.
