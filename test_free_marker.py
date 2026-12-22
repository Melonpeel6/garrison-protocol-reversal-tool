"""Real FREE/button crops plus offline refresh protection regressions."""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np
from PIL import Image

import free_marker as vision
import test_wuyou_helper
import wuyou_helper as app


class FreeMarkerVisionTests(unittest.TestCase):
    def setUp(self):
        self.image = Image.open(Path(__file__).parent/'tests/fixtures/free_with_button.png').convert('RGB')
        self.region = (0, 0, 200, 55)
        self.button = np.asarray(self.image.convert('L'))[55:93, 65:173].copy()

    def test_actual_free_detected_even_with_a_button_only_user_template(self):
        self.assertIsNone(vision.approved_user_word(self.button.shape, self.button.tobytes()))
        score, point = vision.find_free(self.image, self.button, self.region)
        self.assertGreater(score, .99)
        self.assertLess(abs(point[0]-100.5), 2)
        self.assertLess(abs(point[1]-35), 2)

    def test_refresh_button_alone_cannot_authorize_a_refresh(self):
        image = self.image.copy()
        image.paste((20, 20, 20), (0, 0, 200, 55))
        # The old button template still matches, while the FREE word is absent.
        old_score, _ = app.find(image, self.button, (0, 0, 200, 105))
        self.assertGreater(old_score, .99)
        score, _ = vision.find_free(image, self.button, self.region)
        self.assertLess(score, vision.FREE_THRESHOLD)

    def test_counter_changes_do_not_affect_the_free_word(self):
        changed = self.image.copy()
        changed.paste((70, 70, 70), (140, 10, 190, 53))
        score, _ = vision.find_free(changed, region=self.region)
        self.assertGreater(score, .99)

    def test_valid_user_template_is_reduced_to_the_word(self):
        path = Path(__file__).parent/'resources/free_default.png'
        full = cv2.imdecode(np.fromfile(path, dtype=np.uint8), 0)
        word = vision.approved_user_word(full.shape, full.tobytes())
        self.assertIsNotNone(word)
        self.assertLess(word.shape[1], full.shape[1])
        score, _ = vision.find_free(self.image, full, self.region)
        self.assertGreater(score, .99)

    def test_blank_region_is_rejected(self):
        image = Image.new('RGB', (200, 105), (25, 25, 25))
        score, _ = vision.find_free(image, region=self.region)
        self.assertLess(score, vision.FREE_THRESHOLD)

    def test_shifted_free_and_counter_can_be_calibrated_outside_legacy_region(self):
        frame = Image.new('RGB', app.SIZE, (25, 25, 25))
        frame.paste(self.image, (1340, 650))
        selection = (1340, 650, 1540, 755)
        self.assertLess(vision.find_free(frame)[0], vision.FREE_THRESHOLD)
        region = vision.calibrate_free_region(frame, selection)
        self.assertTrue(vision.valid_free_region(region))
        self.assertGreaterEqual(vision.find_free(frame, region=region)[0], vision.FREE_THRESHOLD)

    def test_button_only_selection_does_not_learn_a_paid_refresh(self):
        frame = Image.new('RGB', app.SIZE, (25, 25, 25))
        frame.paste(self.image, (1340, 650))
        with self.assertRaisesRegex(ValueError, '未检测到'):
            vision.calibrate_free_region(frame, (1340, 705, 1540, 755))

    def test_local_report_distinguishes_shifted_marker_from_missing_marker(self):
        helper = app.Helper.__new__(app.Helper)
        helper.templates = {}
        helper.target_library = Mock(enabled=Mock(return_value=[]))
        helper.threshold = Mock(get=Mock(return_value='.93'))
        frame = Image.new('RGB', app.SIZE, (25, 25, 25))
        self.assertIn('商店右侧未识别到', helper.screenshot_report(frame))
        frame.paste(self.image, (1340, 650))
        self.assertIn('其他位置检测到', helper.screenshot_report(frame))
        helper.free_region = vision.calibrate_free_region(frame, (1340, 650, 1540, 755))
        self.assertIn('当前 FREE 位置：已识别', helper.screenshot_report(frame))


class FreeGuardTests(unittest.TestCase):
    setUp = test_wuyou_helper.HelperTests.setUp

    def test_disabled_guard_skips_matching_on_loop_and_retry(self):
        self.helper.free_guard_enabled = False
        before = Image.new('RGB', app.SIZE, 'black')
        after = Image.new('RGB', app.SIZE, 'white')
        with patch.object(app, 'find_free') as match, \
                patch.object(app, 'capture', side_effect=[before, before, after]), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'refresh', return_value=True) as retry:
            self.assertIs(self.helper.ensure_free(42, before), before)
            self.assertTrue(self.helper.verify_refresh(42, before, .1))
        match.assert_not_called()
        retry.assert_called_once_with(42)
        self.assertEqual(self.helper.refresh_attempts, 2)

    def test_disabled_guard_single_test_still_checks_change_once(self):
        self.helper.free_guard_enabled = False
        before = Image.new('RGB', app.SIZE, 'black')
        with patch.object(app, 'find_free') as match, patch.object(app, 'capture', return_value=before), \
                patch.object(self.helper, 'get_game_target', return_value=42), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'refresh', return_value=True) as refresh, \
                patch.object(self.helper, 'verify_refresh') as verify:
            self.helper.run_refresh_test()
        refresh.assert_called_once_with(42)
        self.assertIs(verify.call_args.args[1], before)
        self.assertEqual(verify.call_args.kwargs['max_attempts'], 1)
        match.assert_not_called()

    def test_disabled_guard_respects_stop_and_focus(self):
        self.helper.free_guard_enabled = False
        self.helper.running.clear()
        with patch.object(app, 'capture') as capture:
            self.assertIsNone(self.helper.ensure_free(42))
        capture.assert_not_called()
        self.helper.running.set()
        self.win.GetForegroundWindow.return_value = 99
        with self.assertRaisesRegex(RuntimeError, '游戏不在前台'):
            self.helper.refresh(42)
        self.win.SendInput.assert_not_called()

    def test_live_guard_checks_configured_region_without_authorizing_other_positions(self):
        helper = self.helper
        helper.free_region = (1358, 650, 1522, 720)
        with patch.object(app, 'find_free', return_value=(.92, (1440, 685))) as find:
            self.assertIs(helper.ensure_free(42, image := Image.new('RGB', app.SIZE)), image)
        find.assert_called_once_with(image, region=helper.free_region)

    def test_logged_near_cutoff_score_passes_independent_threshold(self):
        image = Image.new('RGB', app.SIZE, 'black')
        with patch.object(app, 'find_free', return_value=(.926, (1550, 630))), \
                patch.object(self.helper, 'wait') as wait:
            self.assertIs(self.helper.ensure_free(42, image), image)
        wait.assert_not_called()

    def test_short_lived_miss_recovers_without_sending_input(self):
        frames = [Image.new('RGB', app.SIZE, c) for c in ('black', 'gray', 'white')]
        with patch.object(app, 'find_free', side_effect=[(.6, None), (.88, None), (.98, (1550, 630))]), \
                patch.object(app, 'capture', side_effect=frames[1:]), \
                patch.object(self.helper, 'wait', return_value=True):
            self.assertIs(self.helper.ensure_free(42, frames[0]), frames[2])
        self.win.SendInput.assert_not_called()
        self.helper.save_free_diagnostics.assert_not_called()

    def test_last_sample_can_still_recover(self):
        image = Image.new('RGB', app.SIZE, 'black')
        with patch.object(app, 'find_free', side_effect=[(.4, None)]*7+[(.98, (1550, 630))]) as find, \
                patch.object(app, 'capture', return_value=image), \
                patch.object(self.helper, 'wait', return_value=True):
            self.assertIs(self.helper.ensure_free(42, image), image)
        self.assertEqual(find.call_count, 8)

    def test_persistent_absence_saves_diagnostics_and_never_sends_d(self):
        image = Image.new('RGB', app.SIZE, 'black')
        with patch.object(app, 'find_free', return_value=(.6, None)) as find, \
                patch.object(app, 'capture', return_value=image), \
                patch.object(self.helper, 'wait', return_value=True):
            with self.assertRaisesRegex(RuntimeError, '连续复核8帧'):
                self.helper.ensure_free(42, image)
        self.assertEqual(find.call_count, 8)
        self.helper.save_free_diagnostics.assert_called_once()
        self.win.SendInput.assert_not_called()

    def test_stop_during_free_wait_prevents_input(self):
        image = Image.new('RGB', app.SIZE, 'black')
        with patch.object(app, 'find_free', return_value=(.6, None)), \
                patch.object(self.helper, 'wait', return_value=False):
            self.assertIsNone(self.helper.ensure_free(42, image))
        self.win.SendInput.assert_not_called()

    def test_focus_loss_during_free_wait_stops_immediately(self):
        image = Image.new('RGB', app.SIZE, 'black')
        self.win.GetForegroundWindow.return_value = 99
        with patch.object(app, 'find_free', return_value=(.6, None)):
            with self.assertRaisesRegex(RuntimeError, '游戏不在前台'):
                self.helper.ensure_free(42, image)
        self.win.SendInput.assert_not_called()

    def test_previous_free_success_is_not_cached_for_the_next_check(self):
        image = Image.new('RGB', app.SIZE, 'black')
        with patch.object(app, 'find_free', side_effect=[(.99, (1550, 630))]+[(.2, None)]*8), \
                patch.object(app, 'capture', return_value=image), \
                patch.object(self.helper, 'wait', return_value=True):
            self.assertIs(self.helper.ensure_free(42, image), image)
            with self.assertRaisesRegex(RuntimeError, '未发送 D'):
                self.helper.ensure_free(42, image)

    def test_free_does_not_block_buying_a_stable_target(self):
        with patch.object(app, 'game_window', return_value=42), \
                patch.object(app, 'capture'), \
                patch.object(app, 'find', return_value=(.999, (400, 950))), \
                patch.object(app, 'find_free', return_value=(.1, None)) as free, \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'refresh') as refresh, \
                patch.object(self.helper, 'click', return_value=True) as buy:
            self.helper.run(.85, .99, 200)
        buy.assert_called_once()
        refresh.assert_not_called()
        free.assert_not_called()

    def test_target_appearing_during_free_wait_is_bought_before_refreshing(self):
        frames = [Image.new('RGB', app.SIZE, c) for c in ('black', 'gray', 'white', 'white')]
        with patch.object(app, 'game_window', return_value=42), \
                patch.object(app, 'capture', side_effect=frames), \
                patch.object(app, 'find', side_effect=[(.2, (400, 950))]+[(.99, (400, 950))]*3), \
                patch.object(app, 'find_free', side_effect=[(.2, None), (.99, (1550, 630))]), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'refresh') as refresh, \
                patch.object(self.helper, 'click', return_value=True) as buy:
            self.helper.run(.85, .93, 200)
        buy.assert_called_once()
        refresh.assert_not_called()

    def test_delayed_shop_response_during_free_wait_does_not_resend_d(self):
        before = Image.new('RGB', app.SIZE, 'black')
        after = Image.new('RGB', app.SIZE, 'white')
        with patch.object(app, 'capture', side_effect=[before, before, after]), \
                patch.object(app, 'find_free', side_effect=[(.2, None), (.99, (1550, 630))]), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'refresh') as retry:
            self.assertTrue(self.helper.verify_refresh(42, before, .85))
        retry.assert_not_called()
        self.assertEqual(self.helper.refresh_attempts, 1)


if __name__ == '__main__':
    unittest.main()
