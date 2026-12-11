from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone

from marketplace import (
    close_listing,
    confirm_listing_sale,
    create_listing,
    expire_listings,
    mark_listing_pending_sale,
    get_listing,
    get_market_stats,
    get_seller_profile,
    init_marketplace_db,
    list_favorites,
    list_pending_reports,
    list_pending_expired_card_updates,
    mark_listing_card_synced,
    review_report,
    register_seller,
    report_listing,
    request_seller_verification,
    review_seller,
    review_seller_verification,
    search_listings,
    set_listing_message,
    toggle_favorite,
    update_listing,
)


class MarketplaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "market.sqlite3"
        init_marketplace_db(self.db_path)
        register_seller(self.db_path, 100, 200, "Designer and creator")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def create(self) -> dict:
        return create_listing(self.db_path, 100, 200, "Custom banner", "Graphics",
                              "12.50", "A custom channel banner.")

    def test_listing_create_search_edit_and_close(self) -> None:
        listing = self.create()
        self.assertEqual(listing["price_cents"], 1250)
        self.assertEqual(len(search_listings(self.db_path, 100)), 1)
        edited = update_listing(self.db_path, 100, listing["listing_id"], 200,
                                title="Premium banner", price="15.00")
        self.assertEqual(edited["title"], "Premium banner")
        self.assertEqual(edited["price_cents"], 1500)
        with self.assertRaises(PermissionError):
            update_listing(self.db_path, 100, listing["listing_id"], 999, title="Hijack")
        pending = mark_listing_pending_sale(self.db_path, 100, listing["listing_id"], 200, 300)
        self.assertEqual(pending["status"], "pending_sale")
        sold = confirm_listing_sale(self.db_path, 100, listing["listing_id"], 300)
        self.assertEqual(sold["status"], "sold")
        self.assertEqual(search_listings(self.db_path, 100), [])

    def test_verification_and_completed_sale_review(self) -> None:
        listing = self.create()
        request_seller_verification(self.db_path, 100, 200)
        profile = review_seller_verification(self.db_path, 100, 200, 300, "verified", "Proof reviewed")
        self.assertEqual(profile["status"], "verified")
        mark_listing_pending_sale(self.db_path, 100, listing["listing_id"], 200, 300)
        confirm_listing_sale(self.db_path, 100, listing["listing_id"], 300)
        review_id = review_seller(self.db_path, 100, 200, 300, listing["listing_id"], 5,
                                  "Fast and clear communication.")
        self.assertGreater(review_id, 0)
        with self.assertRaises(ValueError):
            review_seller(self.db_path, 100, 200, 301, listing["listing_id"], 5, "Not the buyer")
        profile = get_seller_profile(self.db_path, 100, 200)
        self.assertEqual(profile["review_count"], 1)
        self.assertEqual(profile["average_rating"], 5.0)
        with self.assertRaises(ValueError):
            review_seller(self.db_path, 100, 200, 300, listing["listing_id"], 5, "Duplicate")

    def test_favorites_and_duplicate_reports(self) -> None:
        listing = self.create()
        listing_id = listing["listing_id"]
        self.assertTrue(toggle_favorite(self.db_path, 100, listing_id, 301))
        self.assertEqual(len(list_favorites(self.db_path, 100, 301)), 1)
        self.assertFalse(toggle_favorite(self.db_path, 100, listing_id, 301))
        self.assertEqual(len(list_favorites(self.db_path, 100, 301)), 0)
        report_id = report_listing(self.db_path, 100, listing_id, 302, "Suspicious link", "Link asks for a login")
        self.assertGreater(report_id, 0)
        self.assertEqual(len(list_pending_reports(self.db_path, 100)), 1)
        with self.assertRaises(ValueError):
            report_listing(self.db_path, 100, listing_id, 302, "Repeated report")

    def test_existing_database_migrates_card_sync_column(self) -> None:
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("ALTER TABLE market_listings DROP COLUMN card_sync_pending")
            before = {row[1] for row in conn.execute("PRAGMA table_info(market_listings)")}
        self.assertNotIn("card_sync_pending", before)
        init_marketplace_db(self.db_path)
        with sqlite3.connect(self.db_path) as conn:
            after = {row[1] for row in conn.execute("PRAGMA table_info(market_listings)")}
        self.assertIn("card_sync_pending", after)

    def test_reviewing_reports_remain_in_staff_queue(self) -> None:
        listing = self.create()
        report_id = report_listing(self.db_path, 100, listing["listing_id"], 302,
                                   "Suspicious link", "Needs manual review")
        review_report(self.db_path, 100, report_id, 303, "reviewing", "Checking evidence")
        queue = list_pending_reports(self.db_path, 100)
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["status"], "reviewing")

    def test_validation_and_seller_restrictions(self) -> None:
        with self.assertRaises(ValueError):
            create_listing(self.db_path, 100, 200, "Bad", "Graphics", "-1", "Nope")
        with self.assertRaises(ValueError):
            create_listing(self.db_path, 100, 200, "Bad", "Graphics", "1", "Nope", "javascript:alert(1)")
        profile = request_seller_verification(self.db_path, 100, 200)
        self.assertEqual(profile["status"], "pending")
        review_seller_verification(self.db_path, 100, 200, 300, "suspended", "Manual safety action")
        with self.assertRaises(ValueError):
            create_listing(self.db_path, 100, 200, "Blocked", "Graphics", "1", "No")


    def test_expiration_archives_listing(self) -> None:
        listing = create_listing(self.db_path, 100, 200, "Short offer", "Graphics",
                                 "3.00", "Expires quickly.", expires_days=1)
        old = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE market_listings SET expires_at=? WHERE listing_id=?",
                         (old, listing["listing_id"]))
        expired = expire_listings(self.db_path, 100)
        self.assertEqual(len(expired), 1)
        self.assertEqual(expired[0]["status"], "expired")
        self.assertEqual(expired[0]["card_sync_pending"], 1)
        self.assertEqual(search_listings(self.db_path, 100), [])
        self.assertEqual(get_listing(self.db_path, 100, listing["listing_id"])["status"], "expired")
        self.assertEqual(len(list_pending_expired_card_updates(self.db_path, 100)), 0,
                         "Listings without a published Discord card do not need a retry")
        set_listing_message(self.db_path, 100, listing["listing_id"], 300, 400)
        pending = list_pending_expired_card_updates(self.db_path, 100)
        self.assertEqual(len(pending), 1)
        self.assertTrue(mark_listing_card_synced(self.db_path, 100, listing["listing_id"]))
        self.assertEqual(list_pending_expired_card_updates(self.db_path, 100), [])

    def test_listing_message_link_requires_existing_listing(self) -> None:
        listing = self.create()
        self.assertTrue(set_listing_message(self.db_path, 100, listing["listing_id"], 300, 400))
        linked = get_listing(self.db_path, 100, listing["listing_id"])
        self.assertEqual(linked["channel_id"], 300)
        self.assertEqual(linked["message_id"], 400)
        self.assertFalse(set_listing_message(self.db_path, 100, 999999, 300, 400))

    def test_market_stats(self) -> None:
        listing = self.create()
        mark_listing_pending_sale(self.db_path, 100, listing["listing_id"], 200, 300)
        confirm_listing_sale(self.db_path, 100, listing["listing_id"], 300)
        stats = get_market_stats(self.db_path, 100)
        self.assertEqual(stats["sold"], 1)
        self.assertEqual(stats["sellers"], 1)


if __name__ == "__main__":
    unittest.main()
