"""Real cropped failure frames and mocked Windows input regression checks."""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from PIL import Image, ImageDraw

from sale_verification import UnitSignature
import test_wuyou_helper
import wuyou_helper as app

FIXTURES = Path(__file__).parent/'tests/fixtures/sale'


class UnitSignatureTests(unittest.TestCase):
    def frames(self, stamp):
        return [Image.open(FIXTURES/f'{stamp}_{part}.png').convert('RGB') for part in ('before', 'bought', 'sold')]

    def test_two_actual_false_failures_are_confirmed_despite_cursor_and_glow(self):
        for stamp in ('214358', '214502'):
            with self.subTest(stamp=stamp):
                before, bought, sold = self.frames(stamp)
                signature = UnitSignature.build(before, bought, (90, 155))
                self.assertTrue(signature.evaluate(bought)['present'])
                self.assertFalse(signature.evaluate(bought)['gone'])
                self.assertTrue(signature.evaluate(sold)['gone'])

    def test_unit_remaining_is_not_sold_even_if_mouse_changes_at_its_feet(self):
        before, bought, _ = self.frames('214502')
        cursor = bought.copy()
        ImageDraw.Draw(cursor).polygon([(90, 155), (110, 175), (100, 175)], fill='white')
        signature = UnitSignature.build(before, bought, (90, 155))
        self.assertFalse(signature.evaluate(cursor)['gone'])
        self.assertTrue(signature.evaluate(cursor)['present'])

    def test_single_disappearing_patch_is_insufficient(self):
        before, bought, sold = self.frames('214502')
        signature = UnitSignature.build(before, bought, (90, 155))
        changed = bought.copy()
        patch = signature.patches[0].region
        changed.paste(sold.crop(patch), patch[:2])
        self.assertFalse(signature.evaluate(changed)['gone'])

    def test_no_unit_change_does_not_create_purchase_evidence(self):
        before, _, _ = self.frames('214502')
        signature = UnitSignature.build(before, before.copy(), (90, 155))
        self.assertFalse(signature.evaluate(before)['present'])
        self.assertFalse(signature.evaluate(before)['gone'])

    def test_border_click_point_produces_bounded_regions(self):
        before = Image.new('RGB', (80, 80), 'gray')
        after = Image.new('RGB', (80, 80), 'white')
        signature = UnitSignature.build(before, after, (0, 0))
        for patch in signature.patches:
            self.assertTrue(0 <= patch.region[0] < patch.region[2] <= 80)
            self.assertTrue(0 <= patch.region[1] < patch.region[3] <= 80)


class SaleFlowTests(unittest.TestCase):
    setUp = test_wuyou_helper.HelperTests.setUp

    def frames(self):
        return test_wuyou_helper.HelperTests.trade_frames(self)

    def test_real_failure_frames_pass_the_complete_sale_confirmation_flow(self):
        self.helper.sell_point = (90, 155)
        for stamp in ('214358', '214502'):
            with self.subTest(stamp=stamp):
                before, bought, sold = [Image.open(FIXTURES/f'{stamp}_{part}.png').convert('RGB')
                                        for part in ('before', 'bought', 'sold')]
                with patch.object(app, 'capture', side_effect=[bought, bought, sold, sold]), \
                        patch.object(self.helper, 'wait', return_value=True), patch.object(self.helper, 'click', return_value=True), \
                        patch.object(self.helper, 'press_key', return_value=True) as key, \
                        patch.object(self.helper, 'save_trade_diagnostics'):
                    self.assertTrue(self.helper.sell_after_purchase(42, before, (70, 165), .01))
                key.assert_called_once_with(42, 0x58, 'X')

    def test_delayed_sale_rechecks_without_sending_second_x(self):
        before, bought, sold = self.frames()
        with patch.object(app, 'capture', side_effect=[bought, bought, bought, sold, sold]), \
                patch.object(self.helper, 'wait', return_value=True), patch.object(self.helper, 'click', return_value=True), \
                patch.object(self.helper, 'press_key', return_value=True) as key, \
                patch.object(self.helper, 'save_trade_diagnostics'):
            self.assertTrue(self.helper.sell_after_purchase(42, before, (400, 950), .01))
        key.assert_called_once_with(42, 0x58, 'X')
        self.assertEqual(self.helper.park_cursor.call_count, 2)

    def test_single_blank_frame_followed_by_present_unit_does_not_confirm_sale(self):
        before, bought, sold = self.frames()
        with patch.object(app, 'capture', side_effect=[bought, bought, sold]+[bought]*11), \
                patch.object(self.helper, 'wait', return_value=True), patch.object(self.helper, 'click', return_value=True), \
                patch.object(self.helper, 'press_key', return_value=True) as key, \
                patch.object(self.helper, 'save_trade_diagnostics'):
            self.assertFalse(self.helper.sell_after_purchase(42, before, (400, 950), .01))
        key.assert_called_once()

    def test_purchase_waits_for_unit_appearance_before_clicking_and_selling(self):
        before, bought, sold = self.frames()
        with patch.object(app, 'capture', side_effect=[before, bought, bought, sold, sold]), \
                patch.object(self.helper, 'wait', return_value=True), patch.object(self.helper, 'click', return_value=True) as click, \
                patch.object(self.helper, 'press_key', return_value=True), patch.object(self.helper, 'save_trade_diagnostics'):
            self.assertTrue(self.helper.sell_after_purchase(42, before, (400, 950), .01))
        click.assert_called_once_with(42, self.helper.sell_point)

    def test_stop_during_sale_confirmation_prevents_further_input(self):
        before, bought, _ = self.frames()
        def wait(_):
            if key.called:
                self.helper.running.clear()
                return False
            return True
        with patch.object(app, 'capture', return_value=bought), \
                patch.object(self.helper, 'wait', side_effect=wait), patch.object(self.helper, 'click', return_value=True), \
                patch.object(self.helper, 'press_key', return_value=True) as key:
            self.assertFalse(self.helper.sell_after_purchase(42, before, (400, 950), .01))
        key.assert_called_once()

    def test_cursor_parking_scales_client_coordinates_and_respects_focus(self):
        with patch.object(app, 'geometry', return_value=(100, 50, 840, 502)):
            self.assertTrue(app.Helper.park_cursor(self.helper, 42))
        self.win.SetCursorPos.assert_called_once_with(110, 60)
        self.win.SetCursorPos.reset_mock()
        self.win.GetForegroundWindow.return_value = 99
        with self.assertRaisesRegex(RuntimeError, '游戏不在前台'):
            app.Helper.park_cursor(self.helper, 42)
        self.win.SetCursorPos.assert_not_called()
