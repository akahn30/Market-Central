"""Discord slash-command layer for the Market Central marketplace foundation."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import discord
from discord import app_commands

from marketplace import (
    close_listing,
    confirm_listing_sale,
    create_listing,
    expire_listings,
    mark_listing_pending_sale,
    delete_listing,
    format_price,
    get_listing,
    get_market_channel,
    get_market_stats,
    get_seller_profile,
    get_seller_reviews,
    increment_listing_views,
    list_favorites,
    list_pending_reports,
    list_pending_expired_card_updates,
    mark_listing_card_synced,
    register_seller,
    report_listing,
    request_seller_verification,
    review_report,
    review_seller,
    review_seller_verification,
    search_listings,
    set_listing_message,
    set_market_channel,
    toggle_favorite,
    update_listing,
    validate_image_url,
)


logger = logging.getLogger("market_central.marketplace")

def register_marketplace_commands(
    tree: app_commands.CommandTree,
    client: discord.Client,
    db_path: str | Path,
    brand: str,
    make_embed: Any,
    green: discord.Color,
    purple: discord.Color,
) -> None:
    """Register the marketplace command groups on the bot's existing command tree."""

    def is_manager(interaction: discord.Interaction) -> bool:
        return isinstance(interaction.user, discord.Member) and (
            interaction.user.guild_permissions.manage_guild
            or interaction.user.guild_permissions.administrator
        )

    def listing_embed(listing: dict[str, Any], title_prefix: str = "") -> discord.Embed:
        status = str(listing.get("status", "active")).upper()
        title = f"{title_prefix}#{listing['listing_id']} • {listing['title']}"
        card = make_embed(title, listing["description"], green if status == "ACTIVE" else purple)
        card.add_field(name="Price", value=format_price(listing), inline=True)
        card.add_field(name="Category", value=listing["category"], inline=True)
        card.add_field(name="Seller", value=f"<@{listing['seller_id']}>", inline=True)
        card.add_field(name="Status", value=status.title(), inline=True)
        card.add_field(name="Views", value=str(listing.get("views", 0)), inline=True)
        if listing.get("expires_at") and status == "ACTIVE":
            try:
                expiration = datetime.fromisoformat(listing["expires_at"])
                card.add_field(name="Expires", value=discord.utils.format_dt(expiration, style="R"), inline=True)
            except (TypeError, ValueError):
                pass
        if listing.get("image_url"):
            card.set_image(url=listing["image_url"])
        card.set_footer(text=f"{brand} • Listing ID {listing['listing_id']}")
        return card

    async def update_published_listing(guild: discord.Guild, listing: dict[str, Any]) -> bool:
        channel_id = listing.get("channel_id")
        message_id = listing.get("message_id")
        if not channel_id or not message_id:
            return False
        channel = guild.get_channel(int(channel_id))
        if not isinstance(channel, discord.TextChannel):
            return False
        try:
            message = await channel.fetch_message(int(message_id))
            await message.edit(embed=listing_embed(listing))
            mark_listing_card_synced(db_path, guild.id, int(listing["listing_id"]))
            return True
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return False

    # Expose the same updater to the startup expiry worker. Assigned to the
    # instance (not the class), it keeps the expected (guild, listing) signature.
    setattr(client, "_marketplace_update_listing", update_published_listing)

    class ListingBrowserView(discord.ui.View):
        def __init__(self, listings: list[dict[str, Any]]) -> None:
            super().__init__(timeout=180)
            self.listings = listings
            self.page = 0
            self.page_size = 5
            self._sync_buttons()

        def _sync_buttons(self) -> None:
            self.previous_button.disabled = self.page <= 0
            self.next_button.disabled = (self.page + 1) * self.page_size >= len(self.listings)

        def render(self) -> discord.Embed:
            start = self.page * self.page_size
            page_items = self.listings[start:start + self.page_size]
            card = make_embed(
                "🛍 Market Central Marketplace",
                "Browse active community listings. Use `/listing view` with a listing ID for full details.",
                purple,
            )
            for item in page_items:
                excerpt = item["description"][:180]
                card.add_field(
                    name=f"#{item['listing_id']} · {item['title'][:180]}",
                    value=(f"**{format_price(item)}** · {item['category']}\n"
                           f"Seller: <@{item['seller_id']}> · Views: {item['views']}\n{excerpt}"),
                    inline=False,
                )
            pages = max(1, (len(self.listings) + self.page_size - 1) // self.page_size)
            card.set_footer(text=f"{brand} • Page {self.page + 1}/{pages} • {len(self.listings)} results shown")
            return card

        @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary, emoji="⬅️")
        async def previous_button(self, interaction: discord.Interaction,
                                  button: discord.ui.Button[Any]) -> None:
            self.page = max(0, self.page - 1)
            self._sync_buttons()
            await interaction.response.edit_message(embed=self.render(), view=self)

        @discord.ui.button(label="Next", style=discord.ButtonStyle.primary, emoji="➡️")
        async def next_button(self, interaction: discord.Interaction,
                              button: discord.ui.Button[Any]) -> None:
            max_page = max(0, (len(self.listings) - 1) // self.page_size)
            self.page = min(max_page, self.page + 1)
            self._sync_buttons()
            await interaction.response.edit_message(embed=self.render(), view=self)

    # ------------------------------------------------------------------
    # Market administration and trust queue
    # ------------------------------------------------------------------
    market = app_commands.Group(name="market", description="Configure and manage the Market Central marketplace.")

    @market.command(name="configure", description="Choose the channel where new listings are published.")
    @app_commands.default_permissions(manage_guild=True)
    async def market_configure(interaction: discord.Interaction, channel: discord.TextChannel) -> None:
        if interaction.guild is None or not is_manager(interaction):
            await interaction.response.send_message("You need Manage Server to configure the marketplace.", ephemeral=True)
            return
        bot_member = interaction.guild.me
        if bot_member is None:
            await interaction.response.send_message("I could not verify my server permissions.", ephemeral=True)
            return
        permissions = channel.permissions_for(bot_member)
        if not (permissions.view_channel and permissions.send_messages and permissions.embed_links
                and permissions.read_message_history):
            await interaction.response.send_message(
                f"I need View Channel, Send Messages, Embed Links, and Read Message History in {channel.mention} before I can publish listings.",
                ephemeral=True,
            )
            return
        set_market_channel(db_path, interaction.guild.id, channel.id, interaction.user.id)
        await interaction.response.send_message(
            embed=make_embed("Marketplace channel saved", f"New listings will be published in {channel.mention}.", green),
            ephemeral=True,
        )

    @market.command(name="stats", description="View marketplace activity and safety statistics.")
    @app_commands.default_permissions(manage_guild=True)
    async def market_stats(interaction: discord.Interaction) -> None:
        if interaction.guild is None or not is_manager(interaction):
            await interaction.response.send_message("You need Manage Server to view marketplace statistics.", ephemeral=True)
            return
        stats = get_market_stats(db_path, interaction.guild.id)
        card = make_embed("📊 Marketplace Overview", "Marketplace records currently stored for this server.", purple)
        card.add_field(name="Active listings", value=str(stats["active"]), inline=True)
        card.add_field(name="Pending buyer confirmation", value=str(stats["pending_sale"]), inline=True)
        card.add_field(name="Completed sales", value=str(stats["sold"]), inline=True)
        card.add_field(name="Archived / expired", value=str(stats["archived"] + stats["expired"]), inline=True)
        card.add_field(name="Seller profiles", value=str(stats["sellers"]), inline=True)
        card.add_field(name="Verified sellers", value=str(stats["verified_sellers"]), inline=True)
        card.add_field(name="Pending reports", value=str(stats["pending_reports"]), inline=True)
        card.add_field(name="Saved listings", value=str(stats["favorites"]), inline=True)
        await interaction.response.send_message(embed=card, ephemeral=True)

    @market.command(name="reports", description="Review open marketplace reports. No automatic accusations are made.")
    @app_commands.default_permissions(manage_guild=True)
    async def market_reports(interaction: discord.Interaction) -> None:
        if interaction.guild is None or not is_manager(interaction):
            await interaction.response.send_message("You need Manage Server to review reports.", ephemeral=True)
            return
        reports = list_pending_reports(db_path, interaction.guild.id, 6)
        if not reports:
            await interaction.response.send_message("There are no pending marketplace reports.", ephemeral=True)
            return
        card = make_embed("🛡️ Open marketplace reports", "Pending and in-review reports are unverified claims. Review evidence before taking action.", purple)
        for report in reports:
            card.add_field(
                name=f"Report #{report['report_id']} · Listing #{report['listing_id']} · {report['listing_title'][:80]}",
                value=(f"Status: {str(report['status']).title()}\n"
                       f"Reporter: <@{report['reporter_id']}> · Seller: <@{report['seller_id']}>\n"
                       f"Reason: {str(report['reason'])[:120]}\n"
                       f"Details: {(report['details'] or 'No additional details')[:320]}"),
                inline=False,
            )
        await interaction.response.send_message(embed=card, ephemeral=True)

    @market.command(name="report-review", description="Record a staff decision on a marketplace report.")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.choices(decision=[
        app_commands.Choice(name="Mark reviewing", value="reviewing"),
        app_commands.Choice(name="Resolve report", value="resolved"),
        app_commands.Choice(name="Dismiss report", value="dismissed"),
    ])
    async def market_report_review(interaction: discord.Interaction, report_id: app_commands.Range[int, 1, 2_147_483_647],
                                   decision: app_commands.Choice[str], note: str = "") -> None:
        if interaction.guild is None or not is_manager(interaction):
            await interaction.response.send_message("You need Manage Server to update reports.", ephemeral=True)
            return
        try:
            report = review_report(db_path, interaction.guild.id, report_id,
                                   interaction.user.id, decision.value, note)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message(
            f"Report #{report_id} marked **{report['status']}**. The review decision was recorded.",
            ephemeral=True,
        )

    tree.add_command(market)

    # ------------------------------------------------------------------
    # Seller profiles and human-reviewed verification
    # ------------------------------------------------------------------
    seller = app_commands.Group(name="seller", description="Manage your seller profile and reputation.")

    @seller.command(name="register", description="Create or update your seller profile.")
    async def seller_register(interaction: discord.Interaction, bio: app_commands.Range[str, 1, 500]) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside Market Central.", ephemeral=True)
            return
        try:
            profile = register_seller(db_path, interaction.guild.id, interaction.user.id, bio)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message(
            embed=make_embed("Seller profile saved", f"Your seller profile is ready. Status: **{profile['status']}**.\n\n{profile['bio']}", green),
            ephemeral=True,
        )

    @seller.command(name="profile", description="View your seller profile or another member's public profile.")
    async def seller_profile(interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside Market Central.", ephemeral=True)
            return
        target = member or interaction.user
        profile = get_seller_profile(db_path, interaction.guild.id, target.id)
        if profile is None:
            await interaction.response.send_message("That member has not registered a seller profile.", ephemeral=True)
            return
        rating = profile.get("average_rating")
        rating_text = f"{float(rating):.1f}/5 ({profile['review_count']} reviews)" if rating is not None else "No completed-sale reviews yet"
        card = make_embed(f"🛍 {target.display_name}'s Seller Profile", profile["bio"] or "No seller bio added.", purple)
        card.add_field(name="Seller status", value=str(profile["status"]).title(), inline=True)
        card.add_field(name="Reputation", value=rating_text, inline=True)
        card.add_field(name="Active listings", value=str(profile["active_listings"]), inline=True)
        card.add_field(name="Completed sales", value=str(profile["completed_listings"]), inline=True)
        card.add_field(name="Member since", value=f"<t:{int(datetime.fromisoformat(profile['created_at']).timestamp())}:D>", inline=True)
        if profile.get("verified_at"):
            card.add_field(name="Verified", value=f"<t:{int(datetime.fromisoformat(profile['verified_at']).timestamp())}:D>", inline=True)
        card.set_thumbnail(url=target.display_avatar.url)
        await interaction.response.send_message(embed=card, ephemeral=True)

    @seller.command(name="apply", description="Submit your seller profile for staff verification review.")
    async def seller_apply(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside Market Central.", ephemeral=True)
            return
        try:
            request_seller_verification(db_path, interaction.guild.id, interaction.user.id)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message(
            "Your verification request is in the staff review queue. Verification is not automatic or guaranteed.",
            ephemeral=True,
        )

    @seller.command(name="verify", description="Approve, reject, suspend, or reinstate a seller profile.")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.choices(decision=[
        app_commands.Choice(name="Approve verification", value="verified"),
        app_commands.Choice(name="Reject request", value="rejected"),
        app_commands.Choice(name="Suspend seller", value="suspended"),
        app_commands.Choice(name="Reinstate seller", value="reinstated"),
    ])
    async def seller_verify(interaction: discord.Interaction, member: discord.Member,
                            decision: app_commands.Choice[str], note: str = "") -> None:
        if interaction.guild is None or not is_manager(interaction):
            await interaction.response.send_message("You need Manage Server to review seller verification.", ephemeral=True)
            return
        try:
            profile = review_seller_verification(db_path, interaction.guild.id, member.id,
                                                 interaction.user.id, decision.value, note)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message(
            embed=make_embed("Seller review recorded", f"{member.mention} is now **{profile['status']}**.\nStaff decision recorded in the audit log.", green),
            ephemeral=True,
        )

    @seller.command(name="reviews", description="View recent completed-sale reviews for a seller.")
    async def seller_reviews(interaction: discord.Interaction, member: discord.Member | None = None) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside Market Central.", ephemeral=True)
            return
        target = member or interaction.user
        reviews = get_seller_reviews(db_path, interaction.guild.id, target.id, 5)
        if not reviews:
            await interaction.response.send_message("No completed-sale reviews have been submitted for this seller.", ephemeral=True)
            return
        card = make_embed(f"⭐ Reviews for {target.display_name}", "Only members reviewing a listing marked sold can submit a review.", purple)
        for item in reviews:
            card.add_field(name=f"Listing #{item['listing_id']} · {item['rating']}/5 stars",
                           value=f"By <@{item['reviewer_id']}>\n{item['comment']}", inline=False)
        await interaction.response.send_message(embed=card, ephemeral=True)

    @seller.command(name="review", description="Review a seller after a listing has been marked sold.")
    async def seller_review(interaction: discord.Interaction, member: discord.Member,
                            listing_id: app_commands.Range[int, 1, 2_147_483_647],
                            rating: app_commands.Range[int, 1, 5],
                            comment: app_commands.Range[str, 1, 800]) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside Market Central.", ephemeral=True)
            return
        try:
            review_seller(db_path, interaction.guild.id, member.id, interaction.user.id,
                          listing_id, rating, comment)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message("Your completed-sale review was recorded. Thank you for the feedback.", ephemeral=True)

    tree.add_command(seller)

    # ------------------------------------------------------------------
    # Listings: publish, browse, edit, close, favorite, and report
    # ------------------------------------------------------------------
    listing_group = app_commands.Group(name="listing", description="Create and browse marketplace listings.")

    @listing_group.command(name="create", description="Publish a listing in the configured marketplace channel.")
    async def listing_create(interaction: discord.Interaction,
                             title: app_commands.Range[str, 1, 100],
                             category: app_commands.Range[str, 1, 40],
                             price: app_commands.Range[str, 1, 20],
                             description: app_commands.Range[str, 1, 1500],
                             image_url: str | None = None,
                             expires_days: app_commands.Range[int, 1, 90] = 30) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside Market Central.", ephemeral=True)
            return
        channel_id = get_market_channel(db_path, interaction.guild.id)
        channel = interaction.guild.get_channel(channel_id or 0)
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message("Marketplace is not configured yet. Staff should run `/market configure`.", ephemeral=True)
            return
        bot_member = interaction.guild.me
        if bot_member is None:
            await interaction.response.send_message("I could not verify my channel permissions.", ephemeral=True)
            return
        permissions = channel.permissions_for(bot_member)
        if not permissions.view_channel or not permissions.send_messages or not permissions.embed_links:
            await interaction.response.send_message(
                f"I cannot publish in {channel.mention}. I need View Channel, Send Messages, and Embed Links there.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        try:
            validated_image = validate_image_url(image_url)
            listing = create_listing(db_path, interaction.guild.id, interaction.user.id,
                                     title, category, price, description, validated_image, expires_days)
        except (ValueError, PermissionError) as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        posted = None
        try:
            posted = await channel.send(embed=listing_embed(listing), allowed_mentions=discord.AllowedMentions.none())
            linked = set_listing_message(db_path, interaction.guild.id, listing["listing_id"], channel.id, posted.id)
            if not linked:
                raise RuntimeError("Listing message could not be linked to its database record")
        except Exception:
            logger.exception("Listing publication failed for listing %s", listing["listing_id"])
            cleanup_ok = True
            if posted is not None:
                try:
                    await posted.delete()
                except discord.HTTPException:
                    cleanup_ok = False
                    logger.exception("Could not remove orphaned listing message %s", posted.id)
            try:
                delete_listing(db_path, interaction.guild.id, listing["listing_id"], interaction.user.id)
            except Exception:
                cleanup_ok = False
                logger.exception("Could not roll back listing record %s", listing["listing_id"])
            status = ("The listing could not be published and cleanup completed. No active listing remains."
                      if cleanup_ok else
                      "The listing publication failed and automatic cleanup was incomplete. Please contact staff so they can reconcile the listing.")
            await interaction.followup.send(status, ephemeral=True)
            return
        await interaction.followup.send(
            f"Your listing **#{listing['listing_id']}** is live in {channel.mention}.", ephemeral=True)

    @listing_group.command(name="browse", description="Search active listings with interactive pages.")
    @app_commands.choices(sort=[
        app_commands.Choice(name="Newest", value="newest"),
        app_commands.Choice(name="Oldest", value="oldest"),
        app_commands.Choice(name="Price: low to high", value="price_low"),
        app_commands.Choice(name="Price: high to low", value="price_high"),
        app_commands.Choice(name="Most viewed", value="popular"),
    ])
    async def listing_browse(interaction: discord.Interaction, query: str | None = None,
                             category: str | None = None,
                             sort: app_commands.Choice[str] | None = None) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside Market Central.", ephemeral=True)
            return
        results = search_listings(db_path, interaction.guild.id, query, category,
                                  sort.value if sort else "newest", limit=25)
        if not results:
            await interaction.response.send_message("No active listings matched those filters.", ephemeral=True)
            return
        view = ListingBrowserView(results)
        await interaction.response.send_message(embed=view.render(), view=view, ephemeral=True)

    @listing_group.command(name="view", description="View a listing and its seller details.")
    async def listing_view(interaction: discord.Interaction,
                           listing_id: app_commands.Range[int, 1, 2_147_483_647]) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside Market Central.", ephemeral=True)
            return
        listing = get_listing(db_path, interaction.guild.id, listing_id)
        if listing is None:
            await interaction.response.send_message("Listing not found.", ephemeral=True)
            return
        if listing["status"] == "active":
            increment_listing_views(db_path, interaction.guild.id, listing_id)
            listing["views"] = int(listing.get("views", 0)) + 1
        card = listing_embed(listing)
        seller_profile = get_seller_profile(db_path, interaction.guild.id, listing["seller_id"])
        if seller_profile:
            rating = seller_profile.get("average_rating")
            trust_text = (f"{float(rating):.1f}/5 from {seller_profile['review_count']} completed-sale reviews"
                          if rating is not None else "No completed-sale reviews yet")
            card.add_field(name="Seller reputation", value=f"{seller_profile['status'].title()} · {trust_text}", inline=False)
        await interaction.response.send_message(embed=card, ephemeral=True)

    @listing_group.command(name="edit", description="Edit your active listing.")
    async def listing_edit(interaction: discord.Interaction,
                           listing_id: app_commands.Range[int, 1, 2_147_483_647],
                           title: app_commands.Range[str, 1, 100] | None = None,
                           category: app_commands.Range[str, 1, 40] | None = None,
                           price: app_commands.Range[str, 1, 20] | None = None,
                           description: app_commands.Range[str, 1, 1500] | None = None,
                           image_url: str | None = None) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside Market Central.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            listing = update_listing(db_path, interaction.guild.id, listing_id, interaction.user.id,
                                     title=title, category=category, price=price,
                                     description=description, image_url=image_url)
        except (ValueError, PermissionError) as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        published = await update_published_listing(interaction.guild, listing)
        status = ("The public listing card was updated." if published else
                  "The listing record changed, but its public card could not be refreshed. Staff should check the marketplace channel.")
        await interaction.followup.send(f"Listing **#{listing_id}**: {status}", ephemeral=True)

    @listing_group.command(name="close", description="Archive your active listing.")
    async def listing_close(interaction: discord.Interaction,
                            listing_id: app_commands.Range[int, 1, 2_147_483_647]) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside Market Central.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            listing = close_listing(db_path, interaction.guild.id, listing_id, interaction.user.id)
        except (ValueError, PermissionError) as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        published = await update_published_listing(interaction.guild, listing)
        status = ("The public listing card was archived." if published else
                  "The listing was archived in the database, but its public card could not be refreshed. Staff should check the marketplace channel.")
        await interaction.followup.send(f"Listing **#{listing_id}**: {status}", ephemeral=True)

    @listing_group.command(name="mark-sold", description="Request buyer confirmation that a sale was completed.")
    async def listing_mark_sold(interaction: discord.Interaction,
                                listing_id: app_commands.Range[int, 1, 2_147_483_647],
                                buyer: discord.Member) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside Market Central.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            listing = mark_listing_pending_sale(db_path, interaction.guild.id, listing_id,
                                                interaction.user.id, buyer.id)
        except (ValueError, PermissionError) as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        published = await update_published_listing(interaction.guild, listing)
        card_note = "" if published else " (The public card needs a staff refresh.)"
        await interaction.followup.send(
            f"Listing **#{listing_id}** is pending confirmation from {buyer.mention}. The sale will only count as completed after that buyer confirms it.{card_note}",
            allowed_mentions=discord.AllowedMentions.none(), ephemeral=True,
        )

    @listing_group.command(name="confirm-sale", description="Confirm a seller's pending sale request for you.")
    async def listing_confirm_sale(interaction: discord.Interaction,
                                   listing_id: app_commands.Range[int, 1, 2_147_483_647]) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside Market Central.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            listing = confirm_listing_sale(db_path, interaction.guild.id, listing_id, interaction.user.id)
        except (ValueError, PermissionError) as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        published = await update_published_listing(interaction.guild, listing)
        card_note = "" if published else " The public listing card may need a staff refresh."
        await interaction.followup.send(
            f"Sale for listing **#{listing_id}** confirmed. You can now leave a seller review with `/seller review`.{card_note}",
            ephemeral=True,
        )

    @listing_group.command(name="favorite", description="Save or remove a listing from your favorites.")
    async def listing_favorite(interaction: discord.Interaction,
                               listing_id: app_commands.Range[int, 1, 2_147_483_647]) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside Market Central.", ephemeral=True)
            return
        try:
            saved = toggle_favorite(db_path, interaction.guild.id, listing_id, interaction.user.id)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message(
            f"Listing **#{listing_id}** {'added to' if saved else 'removed from'} your favorites.",
            ephemeral=True,
        )

    @listing_group.command(name="favorites", description="View your saved listings.")
    async def listing_favorites(interaction: discord.Interaction) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside Market Central.", ephemeral=True)
            return
        results = list_favorites(db_path, interaction.guild.id, interaction.user.id)
        if not results:
            await interaction.response.send_message("You have no saved listings yet.", ephemeral=True)
            return
        card = make_embed("⭐ Your saved listings", "Use `/listing view` with an ID for full details.", purple)
        for item in results[:10]:
            card.add_field(name=f"#{item['listing_id']} · {item['title'][:180]}",
                           value=f"{format_price(item)} · {item['category']} · {item['status'].title()}", inline=False)
        await interaction.response.send_message(embed=card, ephemeral=True)

    @listing_group.command(name="report", description="Send a listing concern to staff for human review.")
    async def listing_report(interaction: discord.Interaction,
                             listing_id: app_commands.Range[int, 1, 2_147_483_647],
                             reason: app_commands.Range[str, 1, 100],
                             details: app_commands.Range[str, 0, 1000] = "") -> None:
        if interaction.guild is None:
            await interaction.response.send_message("Use this command inside Market Central.", ephemeral=True)
            return
        try:
            report_id = report_listing(db_path, interaction.guild.id, listing_id,
                                       interaction.user.id, reason, details)
        except ValueError as exc:
            await interaction.response.send_message(str(exc), ephemeral=True)
            return
        await interaction.response.send_message(
            f"Your concern was sent to staff as report **#{report_id}**. It is a report for review, not a finding of wrongdoing.",
            ephemeral=True,
        )

    tree.add_command(listing_group)
    setattr(client, "_marketplace_update_listing", update_published_listing)


async def start_marketplace_expiry_task(client: discord.Client, db_path: str | Path,
                                       update_listing_callback: Any) -> None:
    """Start a resilient hourly job that archives expirations and retries stale cards."""
    task = getattr(client, "_marketplace_expiry_task", None)
    if task is not None and not task.done():
        return

    async def runner() -> None:
        await client.wait_until_ready()
        while not client.is_closed():
            for guild in client.guilds:
                try:
                    expire_listings(db_path, guild.id)
                    # Failed updates remain flagged in SQLite and are retried on later sweeps.
                    pending = list_pending_expired_card_updates(db_path, guild.id)
                    for listing in pending:
                        try:
                            synced = await update_listing_callback(guild, listing)
                            if not synced:
                                logger.warning("Expired listing card remains pending for listing %s",
                                               listing.get("listing_id"))
                        except discord.HTTPException:
                            logger.exception("Could not update expired listing %s", listing.get("listing_id"))
                        except Exception:
                            logger.exception("Unexpected expired-card sync failure for listing %s",
                                             listing.get("listing_id"))
                except Exception:
                    logger.exception("Marketplace expiry sweep failed for guild %s", guild.id)
            await asyncio.sleep(3600)

    setattr(client, "_marketplace_expiry_task", asyncio.create_task(runner()))


async def stop_marketplace_expiry_task(client: discord.Client) -> None:
    """Cancel and await the expiry task during graceful bot shutdown."""
    task = getattr(client, "_marketplace_expiry_task", None)
    if task is None or task.done():
        return
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
