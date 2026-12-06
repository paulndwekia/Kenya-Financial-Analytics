import unittest

from cbk_refresh_status import determine_refresh_status, is_tbill_feed_healthy


class CbkRefreshStatusTests(unittest.TestCase):
    def test_success_requires_both_required_feeds(self):
        self.assertEqual(determine_refresh_status(True, True), "SUCCESS")

    def test_one_healthy_feed_is_reported_as_partial(self):
        self.assertEqual(determine_refresh_status(True, False), "PARTIAL")
        self.assertEqual(determine_refresh_status(False, True), "PARTIAL")

    def test_two_failed_feeds_are_reported_as_failed(self):
        self.assertEqual(determine_refresh_status(False, False), "FAILED")

    def test_old_database_rows_do_not_mask_a_failed_source_import(self):
        self.assertFalse(is_tbill_feed_healthy(False, 54))

    def test_successful_import_with_synchronized_history_is_healthy(self):
        self.assertTrue(is_tbill_feed_healthy(True, 54))

    def test_empty_synchronization_is_not_treated_as_healthy(self):
        self.assertFalse(is_tbill_feed_healthy(True, 0))


if __name__ == "__main__":
    unittest.main()
