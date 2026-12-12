"""Boundary, stale OCR and end-to-end selection tests without game input."""
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

from operator_targets import OperatorTarget
from purchase_policy import PurchasePolicy
import test_wuyou_helper
import wuyou_helper as app


def targets():
    return [OperatorTarget('wu', '乌有', 'wu.png', template=np.zeros((20, 40), np.uint8)),
            OperatorTarget('other', '其他干员', 'other.png', template=np.ones((20, 40), np.uint8))]


class PurchasePolicyTests(unittest.TestCase):
    def setUp(self):
        self.policy = PurchasePolicy()
        self.wuyou, self.other = targets()

    def test_initial_unknown_balance_only_allows_wuyou(self):
        self.assertTrue(self.policy.allows(self.wuyou))
        self.assertFalse(self.policy.allows(self.other))

    def test_swire_is_eligible_during_funds_protection(self):
        swire = OperatorTarget('swire', '诗怀雅', 'swire.png')
        self.assertTrue(self.policy.allows(swire))
        self.policy.observe(15, .99)
        self.assertTrue(self.policy.allows(swire))
        self.assertFalse(self.policy.allows(self.other))

    def test_explicit_recovery_target_overrides_builtin_names(self):
        self.policy.recovery_target_key = self.other.key
        self.policy.recovery_target_name = self.other.name
        self.policy.observe(15, .99)
        self.assertTrue(self.policy.allows(self.other))
        self.assertFalse(self.policy.allows(self.wuyou))
        self.assertIn(self.other.name, self.policy.caption)
        self.policy.recovery_target_key = ''
        self.policy.recovery_target_name = ''
        self.assertFalse(self.policy.allows(self.other))
        self.assertFalse(self.policy.allows(self.wuyou))

    def test_below_twenty_locks_until_forty(self):
        for amount, allowed in [(60, True), (19, False), (20, False), (39, False), (40, True), (25, True)]:
            with self.subTest(amount=amount):
                self.policy.observe(amount, .99)
                self.assertEqual(self.policy.allows(self.other), allowed)
                self.assertTrue(self.policy.allows(self.wuyou))

    def test_initial_twenty_does_not_trigger_a_below_twenty_rule(self):
        self.policy.observe(20, .99)
        self.assertTrue(self.policy.allows(self.other))

    def test_initial_midrange_is_normal(self):
        self.policy.observe(30, .99)
        self.assertTrue(self.policy.allows(self.other))

    def test_balance_oscillations_do_not_toggle_protection(self):
        self.policy.observe(19, .99)
        for amount in (21, 39, 20, 38, 19, 39):
            self.policy.observe(amount, .99)
            self.assertFalse(self.policy.allows(self.other))
        self.policy.observe(40, .99)
        for amount in (39, 20, 25):
            self.policy.observe(amount, .99)
            self.assertTrue(self.policy.allows(self.other))

    def test_failed_ocr_cannot_reuse_a_previously_high_balance(self):
        self.policy.observe(80, .99)
        self.policy.observe(None)
        self.assertFalse(self.policy.allows(self.other))
        self.assertEqual(self.policy.balance, 80)
        self.policy.observe(30, .99)
        self.assertTrue(self.policy.allows(self.other))

    def test_failed_ocr_preserves_the_low_balance_latch(self):
        self.policy.observe(19, .99)
        self.policy.observe(None)
        self.policy.observe(39, .99)
        self.assertFalse(self.policy.allows(self.other))

    def test_unreliable_high_read_cannot_unlock_protection(self):
        self.policy.observe(19, .99)
        for value, confidence in [(80, .89), (None, .99), (-1, .99), (True, .99), (80, float('nan'))]:
            with self.subTest(value=value, confidence=confidence):
                self.policy.observe(value, confidence)
                self.assertFalse(self.policy.allows(self.other))
                self.assertTrue(self.policy.restricted)

    def test_legacy_and_traditional_wuyou_are_recognized(self):
        for target in [OperatorTarget('legacy_wuyou', '旧版自定义标签', ''), OperatorTarget('new', '烏有', '')]:
            self.assertTrue(self.policy.allows(target))

    def test_custom_limits_use_the_same_hysteresis(self):
        self.policy.set_thresholds(30, 60)
        for amount, allowed in [(29, False), (40, False), (59, False), (60, True), (35, True)]:
            self.policy.observe(amount, .99)
            self.assertEqual(self.policy.allows(self.other), allowed)

    def test_limits_cannot_exceed_ninety_nine_or_overlap(self):
        for lower, upper in [(20, 100), (40, 40), (50, 40), (-1, 40), (True, 40)]:
            with self.subTest(lower=lower, upper=upper), self.assertRaises(ValueError):
                self.policy.set_thresholds(lower, upper)
        self.policy.set_thresholds(98, 99)
        self.policy.observe(97, .99)
        self.assertFalse(self.policy.allows(self.other))
        self.policy.observe(99, .99)
        self.assertTrue(self.policy.allows(self.other))

    def test_applying_new_limits_rechecks_a_confirmed_balance(self):
        self.policy.observe(25, .99)
        self.assertTrue(self.policy.allows(self.other))
        self.policy.set_thresholds(30, 60)
        self.assertFalse(self.policy.allows(self.other))

    def test_invalid_limits_leave_previous_values_unchanged(self):
        with self.assertRaises(ValueError):
            self.policy.set_thresholds(60, 30)
        self.assertEqual((self.policy.low_balance, self.policy.resume_balance), (20, 40))


class PurchaseFlowTests(unittest.TestCase):
    def setUp(self):
        test_wuyou_helper.HelperTests.setUp(self)
        self.wuyou, self.other = targets()
        self.helper.balance_reader = Mock()
        self.helper.money_region = (0, 0, 1, 1)
        self.helper.last_balance_read = 0.
        self.helper.balance_start = None
        self.helper.balance_error = ''
        self.helper.active_targets = [self.wuyou, self.other]
        self.frame = Image.new('RGB', app.SIZE, 'black')

    def test_low_balance_chooses_wuyou_even_if_other_is_leftmost(self):
        self.helper.get_purchase_policy().observe(19, .99)
        with patch.object(app, 'find', return_value=(.99, (800, 950))) as find:
            target, score, _ = self.helper.find_operator(self.frame, .93)
        self.assertIs(target, self.wuyou)
        self.assertEqual(find.call_count, 1)
        self.assertIs(find.call_args.args[1], self.wuyou.template)

    def test_restoring_forty_reincludes_other_enabled_targets(self):
        policy = self.helper.get_purchase_policy()
        policy.observe(19, .99)
        policy.observe(40, .99)
        with patch.object(app, 'find', side_effect=[(.99, (800, 950)), (.99, (400, 950))]):
            target, _, _ = self.helper.find_operator(self.frame, .93)
        self.assertIs(target, self.other)

    def test_all_optional_targets_blocked_returns_a_miss_without_disabling_them(self):
        self.helper.active_targets = [self.other]
        self.helper.get_purchase_policy().observe(19, .99)
        with patch.object(app, 'find') as find:
            self.assertEqual(self.helper.find_operator(self.frame, .93), (None, -1., None))
        self.assertTrue(self.other.enabled)
        find.assert_not_called()

    def run_optional_shop(self, amounts):
        self.helper.active_targets = [self.other]
        self.helper.balance_reader.read.side_effect = amounts
        def refresh(*_):
            self.helper.running.clear()
            return False
        with patch.object(app, 'game_window', return_value=42), \
                patch.object(app, 'capture', return_value=self.frame), \
                patch.object(app, 'find', return_value=(.99, (400, 950))), \
                patch.object(app, 'find_free', return_value=(.99, (1550, 630))), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'refresh', side_effect=refresh) as refresh_mock, \
                patch.object(self.helper, 'click', return_value=True) as buy:
            self.helper.run(.85, .93, 200)
        return buy, refresh_mock

    def test_balance_falling_below_twenty_before_click_skips_other_operator(self):
        buy, refresh = self.run_optional_shop([(25, .99), (19, .99)])
        buy.assert_not_called()
        refresh.assert_called_once()
        self.assertTrue(self.helper.get_purchase_policy().restricted)

    def test_missing_balance_before_click_cannot_use_old_amount(self):
        buy, refresh = self.run_optional_shop([(80, .99), (None, 0.)])
        buy.assert_not_called()
        refresh.assert_called_once()
        self.assertEqual(self.helper.balance, 80)

    def test_low_confidence_balance_before_click_does_not_authorize_purchase(self):
        buy, refresh = self.run_optional_shop([(80, .99), (80, .89)])
        buy.assert_not_called()
        refresh.assert_called_once()

    def test_other_operator_is_bought_after_fresh_sufficient_read(self):
        buy, refresh = self.run_optional_shop([(25, .99), (25, .99)])
        buy.assert_called_once_with(42, (400, 845), count=2)
        refresh.assert_not_called()

    def test_protection_survives_f8_stop_and_next_run_at_thirty(self):
        self.helper.get_purchase_policy().observe(19, .99)
        self.helper.stop()
        self.helper.running.set()
        buy, refresh = self.run_optional_shop([(30, .99)])
        buy.assert_not_called()
        refresh.assert_called_once()
        self.assertTrue(self.helper.get_purchase_policy().restricted)

    def test_balance_recovery_in_a_later_run_restores_purchases(self):
        self.helper.get_purchase_policy().observe(19, .99)
        buy, refresh = self.run_optional_shop([(40, .99), (40, .99)])
        buy.assert_called_once()
        refresh.assert_not_called()

    def test_wuyou_can_be_bought_when_balance_ocr_fails(self):
        self.helper.active_targets = [self.wuyou]
        self.helper.balance_reader.read.return_value = (None, 0.)
        with patch.object(app, 'game_window', return_value=42), \
                patch.object(app, 'capture', return_value=self.frame), \
                patch.object(app, 'find', return_value=(.99, (400, 950))), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'click', return_value=True) as buy:
            self.helper.run(.85, .93, 200)
        buy.assert_called_once()


if __name__ == '__main__':
    unittest.main()
