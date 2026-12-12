"""Coin recognition uses real saved game crops; Windows input is always mocked."""
import ctypes
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock, patch

from PIL import Image
import cv2
import numpy as np

import wuyou_helper as app


class CoinTests(unittest.TestCase):
    def setUp(self):
        self.patch = patch.object(app, 'user32')
        self.win = self.patch.start()
        self.addCleanup(self.patch.stop)
        self.win.GetForegroundWindow.return_value = 42
        self.win.IsIconic.return_value = False
        self.win.GetSystemMetrics.side_effect = {76: 0, 77: 0, 78: 1920, 79: 1080}.__getitem__
        self.events = []

        def record(count, pointer, size):
            event = ctypes.cast(pointer, ctypes.POINTER(app.INPUT)).contents
            self.events.append((event.type, event.mi.dwFlags, event.mi.dx, event.mi.dy))
            return 1

        self.win.SendInput.side_effect = record
        self.h = app.Helper.__new__(app.Helper)
        self.h.running = threading.Event()
        self.h.running.set()
        self.h.active_handle = 42
        self.h.input_method = 'sendinput'
        self.h.loop_enabled = False
        self.h.coin_target = app.DEFAULT_COIN_TARGET
        self.h.say = Mock()
        self.h.save_coin_diagnostics = Mock()
        self.h.templates = {'coin': object()}
        self.h.busy = True
        self.logger_patch = patch.object(app.logger, 'exception')
        self.logger_patch.start()
        self.addCleanup(self.logger_patch.stop)

    def test_drag_holds_button_through_paced_moves_then_releases(self):
        with patch.object(app, 'geometry', return_value=(100, 50, 1680, 1004)), \
                patch.object(self.h, 'wait', return_value=True) as wait:
            self.assertTrue(self.h.drag(42, (1050, 565), (745, 475)))
        flags = [event[1] for event in self.events]
        self.assertEqual(flags[0], 0xC001)
        self.assertEqual(flags[1], 2)
        self.assertEqual(flags[-1], 4)
        self.assertEqual(flags[2:-1], [0xC001]*26)
        self.assertEqual(self.events[-2][2:], (round(845*65535/1919), round(525*65535/1079)))
        intervals = [c.args[0] for c in wait.call_args_list]
        self.assertGreater(len(intervals), 20)
        self.assertGreater(intervals[-2], 0)

    def test_drag_stop_while_held_releases_button(self):
        def wait(seconds):
            if len(self.events) >= 3:
                self.h.running.clear()
                return False
            return True
        with patch.object(app, 'geometry', return_value=(0, 0, 1680, 1004)), \
                patch.object(self.h, 'wait', side_effect=wait):
            self.assertFalse(self.h.drag(42, (1050, 565), (745, 475)))
        self.assertEqual(self.events[-1][1], 4)
        self.assertEqual(sum(event[1] == 2 for event in self.events), 1)

    def test_focus_loss_during_drag_releases_without_more_moves(self):
        def wait(seconds):
            if len(self.events) >= 3:
                self.win.GetForegroundWindow.return_value = 99
            return True
        with patch.object(app, 'geometry', return_value=(0, 0, 1680, 1004)), \
                patch.object(self.h, 'wait', side_effect=wait):
            with self.assertRaisesRegex(RuntimeError, '切出游戏'):
                self.h.drag(42, (1050, 565), (745, 475))
        self.assertEqual(self.events[-1][1], 4)

    def test_changed_window_during_drag_releases(self):
        with patch.object(app, 'geometry', side_effect=[(0, 0, 1680, 1004)]*3 + [(10, 0, 1680, 1004)]), \
                patch.object(self.h, 'wait', return_value=True):
            with self.assertRaisesRegex(RuntimeError, '位置或尺寸'):
                self.h.drag(42, (1050, 565), (745, 475))
        self.assertEqual(self.events[-1][1], 4)

    def test_drag_input_exception_always_releases(self):
        def record(count, pointer, size):
            event = ctypes.cast(pointer, ctypes.POINTER(app.INPUT)).contents
            self.events.append((event.type, event.mi.dwFlags, event.mi.dx, event.mi.dy))
            if len(self.events) == 3:
                raise RuntimeError('input failed')
            return 1
        self.win.SendInput.side_effect = record
        with patch.object(app, 'geometry', return_value=(0, 0, 1680, 1004)), \
                patch.object(self.h, 'wait', return_value=True):
            with self.assertRaisesRegex(RuntimeError, 'input failed'):
                self.h.drag(42, (1050, 565), (745, 475))
        self.assertEqual(self.events[-1][1], 4)

    def test_message_drag_has_held_mousemove_and_correct_release_coordinates(self):
        self.h.input_method = 'message'
        with patch.object(app, 'geometry', return_value=(100, 50, 840, 502)), \
                patch.object(self.h, 'wait', return_value=True):
            self.assertTrue(self.h.drag(42, (1000, 600), (700, 400)))
        calls = [c.args for c in self.win.PostMessageW.call_args_list]
        self.assertEqual(calls[0], (42, 6, 1, 0))
        self.assertEqual(calls[2], (42, 0x201, 1, 500 | (300 << 16)))
        self.assertTrue(all(c[1:3] == (0x200, 1) for c in calls[3:-1]))
        self.assertEqual(calls[-1], (42, 0x202, 0, 350 | (200 << 16)))
        self.win.SendInput.assert_not_called()

    def test_no_drag_input_after_stop_or_focus_loss(self):
        self.h.running.clear()
        self.assertFalse(self.h.drag(42, (1050, 565), (745, 475)))
        self.h.running.set()
        self.win.GetForegroundWindow.return_value = 99
        with self.assertRaises(RuntimeError):
            self.h.drag(42, (1050, 565), (745, 475))
        self.win.SendInput.assert_not_called()

    def test_negative_monitor_coordinates_are_normalized_to_virtual_desktop(self):
        self.win.GetSystemMetrics.side_effect = {76: -1920, 77: 0, 78: 3840, 79: 1080}.__getitem__
        app.absolute_mouse_move(-960, 540)
        self.assertEqual(self.events[0][2:], (round(960*65535/3839), round(540*65535/1079)))

    def test_two_coins_are_dragged_and_confirmed_individually(self):
        a, b = (1050, 565), (1156, 565)
        matches = [(0.99, a), (0.98, a)]+[(0.2, a)]*5+[
                   (0.93, b), (0.92, b)]+[(0.2, b)]*5+[(0.3, (500, 565))]*5
        with patch.object(app, 'capture'), \
                patch.object(app, 'find_coin', side_effect=matches), \
                patch.object(self.h, 'wait', return_value=True), \
                patch.object(self.h, 'drag', return_value=True) as drag:
            self.assertEqual(self.h.collect_coins(42), 2)
        self.assertEqual([c.args for c in drag.call_args_list],
                         [(42, a, app.DEFAULT_COIN_TARGET), (42, b, app.DEFAULT_COIN_TARGET)])

    def test_coin_remaining_after_drag_does_not_trigger_repeat(self):
        point = (1050, 565)
        with patch.object(app, 'capture'), \
                patch.object(app, 'find_coin', return_value=(0.99, point)), \
                patch.object(self.h, 'wait', return_value=True), \
                patch.object(self.h, 'drag', return_value=True) as drag:
            with self.assertRaisesRegex(RuntimeError, '未重复拖拽'):
                self.h.collect_coins(42)
        drag.assert_called_once()

    def test_no_coin_no_drag(self):
        with patch.object(app, 'capture'), \
                patch.object(app, 'find_coin', return_value=(0.3, (500, 565))), \
                patch.object(self.h, 'wait', return_value=True), \
                patch.object(self.h, 'drag') as drag:
            self.assertEqual(self.h.collect_coins(42), 0)
        drag.assert_not_called()

    def test_unstable_coin_no_drag(self):
        with patch.object(app, 'capture'), \
                patch.object(app, 'find_coin', side_effect=[(0.99, (1050, 565))]+[(0.6, (1050, 565))]*5), \
                patch.object(self.h, 'wait', return_value=True), \
                patch.object(self.h, 'drag') as drag:
            with self.assertRaisesRegex(RuntimeError, '仍在变化'):
                self.h.collect_coins(42)
        drag.assert_not_called()

    def test_one_dark_confirmation_frame_does_not_stop_collection(self):
        point = (1050, 565)
        matches = [(0.99, point), (0.4, point), (0.99, point)]+[(0.2, point)]*10
        with patch.object(app, 'capture'), \
                patch.object(app, 'find_coin', side_effect=matches), \
                patch.object(self.h, 'wait', return_value=True), \
                patch.object(self.h, 'drag', return_value=True) as drag:
            self.assertEqual(self.h.collect_coins(42), 1)
        drag.assert_called_once_with(42, point, app.DEFAULT_COIN_TARGET)

    def test_first_frame_miss_is_resampled_before_reporting_empty(self):
        point = (1050, 565)
        matches = [(0.4, None), (0.99, point), (0.99, point)]+[(0.2, point)]*10
        with patch.object(app, 'capture'), \
                patch.object(app, 'find_coin', side_effect=matches), \
                patch.object(self.h, 'wait', return_value=True), \
                patch.object(self.h, 'drag', return_value=True) as drag:
            self.assertEqual(self.h.collect_coins(42), 1)
        drag.assert_called_once()

    def test_flashing_coin_after_drag_is_not_counted_as_collected(self):
        point = (1050, 565)
        matches = [(0.99, point), (0.99, point), (0.2, point),
                   (0.99, point), (0.2, point), (0.99, point)]+[(0.99, point)]*8
        with patch.object(app, 'capture'), \
                patch.object(app, 'find_coin', side_effect=matches), \
                patch.object(self.h, 'wait', return_value=True), \
                patch.object(self.h, 'drag', return_value=True) as drag:
            with self.assertRaisesRegex(RuntimeError, '未确认金币消失'):
                self.h.collect_coins(42)
        drag.assert_called_once()

    def test_same_slot_refill_is_rescanned_after_two_balance_confirmations(self):
        point = (1050, 565)
        self.h.balance_reader = Mock()
        forced_amounts = iter([49, 51, 51, 51, 52])
        locations = [(0.99, point)]*7 + [(0.2, point)]*10

        def balance(_, force=False):
            if force:
                amount = next(forced_amounts)
                self.h.get_purchase_policy().observe(amount, .99)
                return amount

        with patch.object(app, 'capture'), \
                patch.object(app, 'find_coin', side_effect=locations), \
                patch.object(self.h, 'read_balance', side_effect=balance), \
                patch.object(self.h, 'wait', return_value=True), \
                patch.object(self.h, 'drag', return_value=True) as drag:
            self.assertEqual(self.h.collect_coins(42), 2)
        self.assertEqual([call.args for call in drag.call_args_list], [(42, point, app.DEFAULT_COIN_TARGET)]*2)

    def test_late_game_update_can_confirm_without_a_second_drag(self):
        point = (1050, 565)
        matches = [(0.99, point)]*6 + [(0.2, point)]*10
        with patch.object(app, 'capture'), \
                patch.object(app, 'find_coin', side_effect=matches), \
                patch.object(self.h, 'wait', return_value=True), \
                patch.object(self.h, 'drag', return_value=True) as drag:
            self.assertEqual(self.h.collect_coins(42), 1)
        drag.assert_called_once()

    def test_opt_in_skips_unconfirmed_coin_only_in_continuous_mode(self):
        point = (1050, 565)
        self.h.skip_uncertain_coins = True
        with patch.object(app, 'capture'), \
                patch.object(app, 'find_coin', return_value=(.99, point)), \
                patch.object(self.h, 'wait', return_value=True), \
                patch.object(self.h, 'drag', return_value=True) as drag:
            self.h.loop_enabled = True
            self.assertEqual(self.h.collect_coins(42), 0)
            self.assertTrue(self.h.coin_step_skipped)
            self.assertEqual(self.h._coin_observed, {})
            drag.assert_called_once()
            self.h.loop_enabled = False
            with self.assertRaisesRegex(RuntimeError, '未重复拖拽'):
                self.h.collect_coins(42)

    def test_single_spurious_balance_increase_cannot_confirm_replacement(self):
        point = (1050, 565)
        self.h.balance_reader = Mock()
        amounts = iter([49, 51]+[49]*11)

        def balance(_, force=False):
            if force:
                amount = next(amounts)
                self.h.get_purchase_policy().observe(amount, .99)
                return amount

        with patch.object(app, 'capture'), \
                patch.object(app, 'find_coin', return_value=(.99, point)), \
                patch.object(self.h, 'read_balance', side_effect=balance), \
                patch.object(self.h, 'wait', return_value=True), \
                patch.object(self.h, 'drag', return_value=True) as drag:
            with self.assertRaisesRegex(RuntimeError, '未重复拖拽'):
                self.h.collect_coins(42)
        drag.assert_called_once()

    def test_one_lingering_frame_then_sustained_absence_is_accepted(self):
        point = (1050, 565)
        matches = [(0.99, point), (0.99, point), (0.99, point)]+[(0.2, point)]*10
        with patch.object(app, 'capture'), \
                patch.object(app, 'find_coin', side_effect=matches), \
                patch.object(self.h, 'wait', return_value=True), \
                patch.object(self.h, 'drag', return_value=True) as drag:
            self.assertEqual(self.h.collect_coins(42), 1)
        drag.assert_called_once()

    def test_confirmation_never_switches_to_a_different_position(self):
        point, other = (1050, 565), (1080, 565)
        with patch.object(app, 'capture'), \
                patch.object(app, 'find_coin', side_effect=[(.99, point)]+[(.99, other)]*5), \
                patch.object(self.h, 'wait', return_value=True), \
                patch.object(self.h, 'drag') as drag:
            with self.assertRaisesRegex(RuntimeError, '未能复核同一位置'):
                self.h.collect_coins(42)
        drag.assert_not_called()

    def test_stop_during_flicker_confirmation_does_not_drag(self):
        with patch.object(app, 'capture'), \
                patch.object(app, 'find_coin', return_value=(.99, (1050, 565))), \
                patch.object(self.h, 'wait', return_value=False), \
                patch.object(self.h, 'drag') as drag:
            self.assertIsNone(self.h.collect_coins(42))
        drag.assert_not_called()

    def test_stop_during_empty_ground_resampling_returns_without_drag(self):
        with patch.object(app, 'capture'), \
                patch.object(app, 'find_coin', return_value=(.2, None)), \
                patch.object(self.h, 'wait', return_value=False), \
                patch.object(self.h, 'drag') as drag:
            self.assertIsNone(self.h.collect_coins(42))
        drag.assert_not_called()

    def test_standalone_task_pauses_and_clears_active_window(self):
        with patch.object(self.h, 'wait', return_value=True), \
                patch.object(app, 'game_window', return_value=42), \
                patch.object(self.h, 'collect_coins', return_value=2):
            self.h.run_coin_task()
        self.assertFalse(self.h.running.is_set())
        self.assertFalse(self.h.busy)
        self.assertIsNone(self.h.active_handle)


class RealGameCoinRecognitionTests(unittest.TestCase):
    def test_four_coins_with_different_real_highlights(self):
        base = Path(__file__).parent
        template = cv2.imdecode(np.fromfile(base/'resources/coin_default.png', dtype=np.uint8), 0)
        image = Image.open(base/'tests/fixtures/coins_flicker.png').convert('RGB')
        for x1, x2 in [(37, 110), (143, 217), (246, 324), (355, 436)]:
            with self.subTest(tile=x1):
                tile = image.crop((x1, 34, x2, 111))
                score, point = app.find_coin(tile, template, (0, 0, tile.width, tile.height))
                self.assertGreaterEqual(score, app.COIN_THRESHOLD)
                self.assertLess(abs(point[0]-(x2-x1)/2), 6)
                self.assertLess(abs(point[1]-40), 4)

    def test_outer_glow_can_change_without_losing_the_coin(self):
        base = Path(__file__).parent
        template = cv2.imdecode(np.fromfile(base/'resources/coin_default.png', dtype=np.uint8), 0)
        h, w = template.shape
        yy, xx = np.indices(template.shape)
        center = ((xx-w//2)/(w*.39))**2+((yy-h//2)/(h*.39))**2 <= 1
        illuminated = template.astype(np.float32)
        illuminated[~center] = np.clip(illuminated[~center]+50, 0, 255)
        scene = np.full((90, 90), 120, np.uint8)
        scene[20:20+h, 20:20+w] = illuminated
        ordinary_score = float(cv2.matchTemplate(scene, template, cv2.TM_CCOEFF_NORMED).max())
        self.assertLess(ordinary_score, app.COIN_THRESHOLD)
        score, point = app.find_coin(Image.fromarray(scene).convert('RGB'), template, (0, 0, 90, 90))
        self.assertGreaterEqual(score, app.COIN_THRESHOLD)
        self.assertLess(abs(point[0]-(20+w/2)), 2)
        self.assertLess(abs(point[1]-(20+h/2)), 2)

    def test_empty_ground_with_sparkles_is_not_a_coin(self):
        base = Path(__file__).parent
        template = cv2.imdecode(np.fromfile(base/'resources/coin_default.png', dtype=np.uint8), 0)
        scene = np.asarray(Image.open(base/'tests/fixtures/coins_absent.png').convert('RGB')).copy()
        for x, y in [(100, 45), (305, 65), (550, 40), (850, 60)]:
            cv2.line(scene, (x-6, y), (x+6, y), (255, 235, 170), 2)
            cv2.line(scene, (x, y-6), (x, y+6), (255, 235, 170), 2)
        score, _ = app.find_coin(Image.fromarray(scene), template, (0, 0, scene.shape[1], scene.shape[0]))
        # Empty ground must also remain below the stricter post-drag presence cutoff.
        self.assertLess(score, .8)

    def test_real_game_coins_detected_and_empty_ground_rejected(self):
        base = Path(__file__).parent
        # Use the committed reference, independent of the user's calibration.
        path = base/'resources/coin_default.png'
        template = cv2.imdecode(np.fromfile(path, dtype=np.uint8), 0)
        for filename, expected in [('coins_present.png', True), ('coins_absent.png', False)]:
            crop = Image.open(base/'tests/fixtures'/filename).convert('RGB')
            score, point = app.find_coin(crop, template, (0, 0, crop.width, crop.height))
            self.assertEqual(score >= app.COIN_THRESHOLD, expected, (filename, score, point))
            if expected:
                self.assertGreater(score, 0.98)
                self.assertLess(abs(point[0] - 840), 3)
                self.assertLess(abs(point[1] - 65), 3)
                # Suppress the first real coin and verify the second independently.
                crop.paste((160, 160, 160), (805, 30, 875, 100))
                second, p2 = app.find_coin(crop, template, (0, 0, crop.width, crop.height))
                self.assertGreater(second, 0.9)
                self.assertLess(abs(p2[0] - 946), 3)


if __name__ == '__main__':
    unittest.main(verbosity=2)
