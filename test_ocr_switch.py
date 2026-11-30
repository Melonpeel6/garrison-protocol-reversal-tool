import unittest
from unittest.mock import Mock
from types import SimpleNamespace
import wuyou_helper as app
from purchase_policy import PurchasePolicy


class OCRSwitchTests(unittest.TestCase):
    def test_disabled_ocr_skips_engine_even_for_forced_balance_reads(self):
        h = app.Helper.__new__(app.Helper)
        h.purchase_policy = PurchasePolicy(enabled=False)
        h.balance_reader = Mock()
        self.assertEqual(h.read_balance(None, force=True), 0)
        h.balance_reader.read.assert_not_called()
        self.assertFalse(h.purchase_policy.valid)

    def test_disabled_guard_allows_optional_targets_and_reenable_requires_fresh_balance(self):
        policy = PurchasePolicy(enabled=False)
        optional = SimpleNamespace(is_wuyou=False)
        self.assertTrue(policy.allows(optional))
        self.assertIn('资金保护暂停', policy.caption)
        policy.enabled = True
        policy.observe(None)
        self.assertFalse(policy.allows(optional))
        policy.observe(50, .99)
        self.assertTrue(policy.allows(optional))
