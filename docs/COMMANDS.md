# Commands

## Health and information

- `/ping` - Check bot latency and responsiveness.
- `/about` - Show bot information.

## Server setup and welcome

- `/setup [staff_role]` - Create or refresh welcome and support-channel setup.
- `/welcome setup channel [message]` - Configure the welcome destination and text.
- `/welcome test` - Send a clearly formatted welcome preview.
- `/welcome disable` - Disable automatic join welcomes.

Automatic real join welcomes require Server Members Intent in the Discord Developer Portal and `ENABLE_MEMBER_INTENT=true` in Railway.

## Support tickets

- `/tickets setup [panel_channel] [log_channel] [staff_role]` - Create or refresh the ticket panel and private log destination.
- `/tickets close` - Close the current ticket, where the user has permission.

## Marketplace administration

- `/market configure channel` - Set the channel where listings are published. Manage Server required.
- `/market stats` - Show marketplace statistics. Manage Server required.
- `/market reports` - Show pending reports for human review. Manage Server required.
- `/market report-review` - Record a report review decision. Manage Server required.

## Seller tools

- `/seller register bio` - Create or update your seller profile.
- `/seller profile [member]` - View a seller profile.
- `/seller apply` - Request staff verification.
- `/seller verify member decision [note]` - Staff verification decision. Manage Server required.
- `/seller reviews [member]` - View recent completed-sale reviews.
- `/seller review member listing_id rating comment` - Review a seller after the buyer-confirmed sale.

## Listing tools

- `/listing create` - Publish a listing after marketplace configuration and seller registration.
- `/listing browse [query] [category] [sort]` - Browse and paginate active listings.
- `/listing view listing_id` - View a listing.
- `/listing edit listing_id` - Edit your active listing.
- `/listing close listing_id` - Archive your listing.
- `/listing favorite listing_id` - Toggle a saved listing.
- `/listing favorites` - View your saved listings.
- `/listing report listing_id reason [details]` - Send a listing concern to staff.
- `/listing mark-sold listing_id buyer` - Ask a buyer to confirm a sale.
- `/listing confirm-sale listing_id` - Confirm a sale when you are the buyer selected by the seller.

## Webhooks and moderation

- `/webhooks create channel` - Create and test a branded webhook; its URL is secret.
- `/announce channel title message` - Send a branded announcement.
- `/moderation purge amount` - Remove a limited number of recent messages; staff permissions apply.
- `/moderation timeout member duration reason` - Apply a moderation timeout; role hierarchy and permissions apply.

See [MARKETPLACE_V2.md](MARKETPLACE_V2.md) for marketplace behavior and known limitations, and [SECURITY.md](SECURITY.md) for security boundaries.
