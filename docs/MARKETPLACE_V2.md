# Market Central V2: Marketplace Foundation

This release adds the first integrated marketplace layer to the existing bot. It is a foundation, not a claim that every item in the larger V2 roadmap is finished.

## Available command groups

### Marketplace listings

- `/market configure channel` chooses the channel for new listings. Requires Manage Server.
- `/market stats` shows listing, seller, review, favorite, and report counts. Requires Manage Server.
- `/market reports` displays pending reports for human review. Requires Manage Server.
- `/market report-review` records a staff decision: reviewing, resolved, or dismissed. Requires Manage Server.
- `/listing create` publishes a listing with a title, category, price, description, optional image, and 1-90 day expiration.
- `/listing browse` searches active listings by text/category and supports newest, oldest, price, and view-count sorting. Results have previous/next buttons.
- `/listing view` opens an individual listing and increments its view count while active.
- `/listing edit` lets the listing owner update active listing details.
- `/listing close` archives an active or pending-sale listing.
- `/listing favorite` saves or removes an active listing from a member's favorites.
- `/listing favorites` shows a member's saved listings.
- `/listing report` submits a concern for staff review. It does not automatically label or punish the seller.
- `/listing mark-sold` lets the seller request sale confirmation from a buyer.
- `/listing confirm-sale` lets only that named buyer confirm the sale.

### Seller profiles and reputation

- `/seller register` creates or updates a seller bio.
- `/seller profile` displays a public seller summary and reputation statistics.
- `/seller apply` requests staff verification.
- `/seller verify` approves, rejects, suspends, or reinstates a profile. Requires Manage Server and records a staff decision.
- `/seller reviews` displays recent seller feedback.
- `/seller review` lets only the buyer who confirmed a completed sale submit one rating and review for that listing.

## Trust and data rules

- Reports are unverified claims and enter a human-review queue. The bot does not automatically accuse or ban a member based on a report or score.
- A listing marked as sold is not counted as a completed sale until the buyer selected by the seller confirms it in Discord.
- Only that confirming buyer can submit the review for that listing. Duplicate reviews are rejected.
- Seller verification is a staff decision, not an automated trust score.
- The bot does not process payments, hold funds, guarantee delivery, escrow transactions, or guarantee that any trade is safe.
- Listing expiration is stored in UTC and handled by an hourly background job. Expired listing cards are updated when Discord permissions allow it.
- Marketplace tables are created additively in the existing SQLite database. Existing ticket and guild configuration tables are preserved.

## Configuration

1. Ensure the Market Central bot can view, send messages, and embed links in the listing channel.
2. Run `/market configure` in the chosen marketplace channel.
3. Members use `/seller register` before publishing.
4. Staff should review verification requests with `/seller verify` only after checking evidence independently.

## Not included yet

This foundation does not yet include payment processing, escrow, dispute arbitration, automatic external fraud scoring, file uploads, listing promotion purchases, a full buyer history, notification subscriptions, advanced seller analytics, giveaways, partnership/referral tracking, or AI features. These should be separate, tested increments. Ticket functionality remains in the existing ticket system; it has not been migrated away from Ticket Tool in this release.
