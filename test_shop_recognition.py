"""Temporal recognition failures reproduced without game input."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from PIL import Image
import numpy as np

from shop_recognition import scan_shop, name_motion
import wuyou_helper as app
import test_wuyou_helper


class ShopRecognitionTests(unittest.TestCase):
    def setUp(self):
        self.target = SimpleNamespace(key='wu', name='乌有')
        self.image = Image.new('RGB', app.SIZE, 'gray')

    def scan(self, matches, **kwargs):
        read = Mock(side_effect=[(self.target, score, point) for score, point in matches])
        wait = Mock(return_value=True)
        result = scan_shop(self.image, read, lambda: self.image, wait, lambda: True, .93, **kwargs)
        return result, wait

    def test_one_flickering_frame_does_not_pause_or_lose_operator(self):
        result, _ = self.scan([(.935, (400, 950)), (.89, (400, 951)), (.97, (402, 950))])
        self.assertEqual(result.state, 'target')
        self.assertEqual(result.samples, 3)

    def test_shifted_card_is_reacquired_at_its_new_position(self):
        result, _ = self.scan([(.98, (400, 950)), (.98, (425, 950)), (.99, (427, 951))])
        self.assertEqual(result.state, 'target')
        self.assertEqual(result.point, (427, 951))

    def test_log_example_09259_holds_shop_until_strict_hits_appear(self):
        result, wait = self.scan([(.9259, (650, 948)), (.92, (651, 949)), (.96, (652, 950)), (.97, (652, 950))])
        self.assertEqual(result.state, 'target')
        self.assertEqual(wait.call_count, 3)
        self.assertTrue(all(0 <= call.args[0] <= .06 for call in wait.call_args_list))

    def test_persistent_subthreshold_resemblance_gets_full_window_without_stalling(self):
        result, _ = self.scan([(.9259, (400, 950))]*16)
        self.assertEqual(result.state, 'empty')
        self.assertEqual(result.samples, 16)
        self.assertIsNone(result.target)

    def test_false_positive_disappearing_recovers_to_confirmed_empty(self):
        result, _ = self.scan([(.98, (400, 950))]+[(.4, (400, 950))]*3)
        self.assertEqual(result.state, 'empty')

    def test_stable_shop_without_targets_uses_three_frames(self):
        result, _ = self.scan([(.4, (400, 950))]*3)
        self.assertEqual(result.state, 'empty')
        self.assertEqual(result.samples, 3)

    def test_animated_names_do_not_authorize_refresh_from_weak_match(self):
        with patch('shop_recognition.name_motion', return_value=10.):
            result, _ = self.scan([(.4, (400, 950))]*16)
        self.assertEqual(result.state, 'uncertain')

    def test_different_operator_or_card_position_cannot_confirm_previous_hit(self):
        other = SimpleNamespace(key='other', name='另一干员')
        read = Mock(side_effect=[(self.target, .99, (400, 950)), (other, .99, (400, 950)),
                                 (other, .99, (800, 950))])
        result = scan_shop(self.image, read, lambda: self.image, Mock(return_value=True), lambda: True, .93, max_frames=3)
        self.assertEqual(result.state, 'uncertain')

    def test_stop_while_confirming_never_returns_buy(self):
        result = scan_shop(self.image, lambda *_: (self.target, .99, (400, 950)), lambda: self.image,
                           lambda _: False, lambda: True, .93)
        self.assertEqual(result.state, 'stopped')

    def test_actual_name_region_motion_ignores_unrelated_battle_animation(self):
        other = self.image.copy()
        other.paste('white', (0, 0, 1680, 700))
        other.paste('white', (175, 975, 1430, 1004))
        self.assertEqual(name_motion(self.image, other), 0.)
        other.paste('white', (200, 920, 600, 970))
        self.assertGreater(name_motion(self.image, other), 3.)


class RecoveryFlowTests(unittest.TestCase):
    setUp = test_wuyou_helper.HelperTests.setUp

    def test_recovered_operator_is_bought_without_any_d_or_pause(self):
        image = Image.new('RGB', app.SIZE, 'gray')
        with patch.object(app, 'capture', return_value=image), \
                patch.object(app, 'game_window', return_value=42), \
                patch.object(app, 'find', side_effect=[(.935, (400, 950)), (.89, (400, 950)), (.97, (402, 950))]), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'click', return_value=True) as buy, \
                patch.object(self.helper, 'refresh') as refresh:
            self.helper.run(.01, .93, 200)
        buy.assert_called_once_with(42, (402, 845), count=2)
        refresh.assert_not_called()
        self.assertIn('自动暂停', self.helper.say.call_args.args[0])

    def test_near_target_during_refresh_retry_prevents_extra_d(self):
        image = Image.new('RGB', app.SIZE, 'gray')
        with patch.object(app, 'capture', return_value=image), \
                patch.object(app, 'find', return_value=(.9259, (400, 950))), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'refresh') as refresh:
            self.assertTrue(self.helper.verify_refresh(42, image, .01, search_threshold=.93))
        refresh.assert_not_called()
        self.assertEqual(self.helper.refresh_attempts, 1)

    def test_region_matching_is_equivalent_to_full_frame_grayscale(self):
        rng = np.random.default_rng(891)
        pixels = rng.integers(0, 255, (1004, 1680, 3), dtype=np.uint8)
        image = Image.fromarray(pixels)
        template = app.gray(image.crop((710, 930, 750, 950)))
        import cv2
        roi = app.gray(image)[900:1004, 165:1438]
        _, score, _, loc = cv2.minMaxLoc(cv2.matchTemplate(roi, template, cv2.TM_CCOEFF_NORMED))
        new_score, new_point = app.find(image, template, app.SHOP_REGION)
        self.assertAlmostEqual(new_score, score)
        self.assertEqual(new_point, (165+loc[0]+20, 900+loc[1]+10))

    def test_continuous_animation_is_bounded_and_never_refreshes_or_clicks(self):
        from shop_recognition import ShopDecision
        image = Image.new('RGB', app.SIZE, 'gray')
        uncertain = ShopDecision('uncertain', image, samples=16, trace=[])
        with patch.object(app, 'game_window', return_value=42), patch.object(app, 'capture', return_value=image), \
                patch.object(app, 'scan_shop', return_value=uncertain) as scan, \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'record_shop_uncertainty') as diagnostics, \
                patch.object(self.helper, 'click') as buy, patch.object(self.helper, 'refresh') as refresh:
            self.helper.run(.01, .93, 200)
        self.assertEqual(scan.call_count, 3)
        self.assertEqual(diagnostics.call_count, 3)
        buy.assert_not_called()
        refresh.assert_not_called()
        self.assertIn('复检3轮', self.helper.say.call_args.args[0])
