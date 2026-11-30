"""Offline regression checks. All game capture and Windows input are mocked."""
import ctypes
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

import numpy as np
from PIL import Image

import wuyou_helper as app
from operator_targets import OperatorTarget


class HelperTests(unittest.TestCase):
    def setUp(self):
        self.inputs = patch.object(app, 'user32')
        self.win = self.inputs.start()
        self.addCleanup(self.inputs.stop)
        self.win.GetForegroundWindow.return_value = 42
        self.win.IsIconic.return_value = False
        self.win.GetAsyncKeyState.return_value = 0
        self.win.MapVirtualKeyW.return_value = 0x20
        self.win.MapVirtualKeyW.side_effect = lambda key, mode: 0x2D if key == 0x58 else 0x20
        self.logger_patch = patch.object(app.logger, 'exception')
        self.logger_patch.start()
        self.addCleanup(self.logger_patch.stop)
        self.events = []

        def record_input(count, pointer, size):
            event = ctypes.cast(pointer, ctypes.POINTER(app.INPUT)).contents
            self.assertEqual(count, 1)
            self.assertEqual(size, ctypes.sizeof(app.INPUT))
            if event.type == 1:
                self.events.append(('key', event.ki.wVk, event.ki.wScan, event.ki.dwFlags))
            else:
                self.events.append(('mouse', event.mi.dwFlags))
            return 1

        self.win.SendInput.side_effect = record_input
        self.helper = app.Helper.__new__(app.Helper)
        self.helper.running = threading.Event()
        self.helper.running.set()
        self.helper.active_handle = 42
        self.helper.busy = True
        self.helper.input_method = 'sendinput'
        self.helper.input_choice = Mock(get=Mock(return_value='窗口消息（MAA默认）'))
        self.helper.sell_enabled = False
        self.helper.sell_point = app.DEFAULT_SELL_POINT
        self.helper.sell_point_confirmed = self.helper.coin_target_confirmed = True
        self.helper.auto_sell = Mock(get=Mock(return_value=False))
        self.helper.auto_collect = Mock(get=Mock(return_value=False))
        self.helper.collect_enabled = False
        self.helper.loop_enabled = False
        self.helper.continuous = Mock(get=Mock(return_value=False))
        self.helper.coin_target = app.DEFAULT_COIN_TARGET
        self.helper.save_settings = Mock()
        self.helper.previous = {}
        self.helper.templates = {'free': object(), 'wuyou': object()}
        target = OperatorTarget('legacy_wuyou', '乌有', 'wuyou.png', template=np.zeros((20, 40), dtype=np.uint8))
        self.helper.active_targets = [target]
        self.helper.target_library = Mock(enabled=Mock(return_value=[target]))
        self.helper.root = Mock()
        self.helper.status = Mock()
        self.helper.say = Mock()
        self.helper.save_free_diagnostics = Mock()

    def run_shop(self, matches, limit=2, wait=None):
        operators = [m for m in matches if m[1][1] >= 900] or [(.4, (400, 950))]
        frees = [m for m in matches if m[1][1] < 900] or [(.99, (0, 0))]
        free_samples = iter(frees)
        with patch.object(app, 'game_window', return_value=42), \
                patch.object(app, 'capture'), \
                patch.object(app, 'find', side_effect=operators), \
                patch.object(app, 'find_free', side_effect=lambda *_: next(free_samples, frees[-1])), \
                patch.object(self.helper, 'wait', side_effect=wait, return_value=True), \
                patch.object(self.helper, 'click', return_value=True) as buy, \
                patch.object(self.helper, 'verify_refresh', return_value=True), \
                patch.object(self.helper, 'refresh', return_value=True) as refresh:
            self.helper.run(0.85, 0.93, limit)
        self.assertFalse(self.helper.running.is_set())
        self.assertFalse(self.helper.busy)
        self.assertIsNone(self.helper.active_handle)
        return buy, refresh

    def test_buy_once_then_pause(self):
        buy, refresh = self.run_shop([(0.99, (0, 0)), (0.98, (400, 950)),
                                      (0.99, (0, 0)), (0.98, (402, 951))])
        buy.assert_called_once_with(42, (402, 846), count=2)
        refresh.assert_not_called()
        self.assertIn('自动暂停', self.helper.say.call_args.args[0])

    def test_refresh_then_buy(self):
        buy, refresh = self.run_shop([(0.99, (0, 0)), (0.5, (400, 950)),
                                      (0.99, (0, 0)), (0.98, (400, 950)),
                                      (0.99, (0, 0)), (0.98, (400, 950))])
        refresh.assert_called_once_with(42)
        buy.assert_called_once()

    def test_buy_then_sell_once_and_pause(self):
        self.helper.sell_enabled = True
        with patch.object(self.helper, 'sell_after_purchase', return_value=True) as sell:
            buy, refresh = self.run_shop([(0.99, (0, 0)), (0.98, (400, 950)),
                                          (0.99, (0, 0)), (0.98, (402, 951))])
        buy.assert_called_once_with(42, (402, 846), count=2)
        sell.assert_called_once()
        self.assertEqual(sell.call_args.args[0], 42)
        self.assertEqual(sell.call_args.args[2:], ((402, 951), 0.85))
        refresh.assert_not_called()

    def test_successful_sale_collects_coins_then_pauses(self):
        self.helper.sell_enabled = True
        self.helper.collect_enabled = True
        with patch.object(self.helper, 'sell_after_purchase', return_value=True), \
                patch.object(self.helper, 'collect_coins', return_value=2) as collect:
            self.run_shop([(0.99, (0, 0)), (0.98, (400, 950)),
                           (0.99, (0, 0)), (0.98, (400, 950))])
        collect.assert_called_once_with(42)
        self.assertIn('2处金币', self.helper.say.call_args.args[0])

    def test_unconfirmed_sale_does_not_collect_coins(self):
        self.helper.sell_enabled = True
        self.helper.collect_enabled = True
        with patch.object(self.helper, 'sell_after_purchase', return_value=False), \
                patch.object(self.helper, 'collect_coins') as collect:
            self.run_shop([(0.99, (0, 0)), (0.98, (400, 950)),
                           (0.99, (0, 0)), (0.98, (400, 950))])
        collect.assert_not_called()

    def trade_frames(self):
        before = Image.new('RGB', app.SIZE, (180, 180, 180))
        bought = before.copy()
        x, y = self.helper.sell_point
        bought.paste((20, 20, 20), (x-28, y-25, x+28, y+25))
        bought.paste((30, 30, 30), (335, 800, 465, 975))
        sold = bought.copy()
        sold.paste((180, 180, 180), (x-28, y-25, x+28, y+25))
        return before, bought, sold

    def test_sale_selects_fixed_unit_before_x(self):
        before, bought, sold = self.trade_frames()
        actions = []
        with patch.object(app, 'capture', side_effect=[bought, sold]), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'click', side_effect=lambda *args: actions.append(('click', args)) or True), \
                patch.object(self.helper, 'press_key', side_effect=lambda *args: actions.append(('key', args)) or True), \
                patch.object(self.helper, 'save_trade_diagnostics'):
            self.assertTrue(self.helper.sell_after_purchase(42, before, (400, 950), 0.85))
        self.assertEqual(actions, [('click', (42, app.DEFAULT_SELL_POINT)), ('key', (42, 0x58, 'X'))])
        self.assertIn('已确认位置恢复', self.helper.say.call_args.args[0])

    def test_no_sale_when_purchase_did_not_change_card(self):
        before, _, _ = self.trade_frames()
        with patch.object(app, 'capture', return_value=before), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'click') as select, \
                patch.object(self.helper, 'press_key') as key, \
                patch.object(self.helper, 'save_trade_diagnostics'):
            with self.assertRaisesRegex(RuntimeError, '未点击卖出位置或按 X'):
                self.helper.sell_after_purchase(42, before, (400, 950), 0.85)
        select.assert_not_called()
        key.assert_not_called()

    def test_no_sale_when_fixed_position_did_not_change(self):
        before, bought, sold = self.trade_frames()
        with patch.object(app, 'capture', return_value=sold), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'click') as select, \
                patch.object(self.helper, 'press_key') as key, \
                patch.object(self.helper, 'save_trade_diagnostics'):
            with self.assertRaises(RuntimeError):
                self.helper.sell_after_purchase(42, before, (400, 950), 0.85)
        select.assert_not_called()
        key.assert_not_called()

    def test_stop_after_select_does_not_send_x(self):
        before, bought, _ = self.trade_frames()
        with patch.object(app, 'capture', return_value=bought), \
                patch.object(self.helper, 'wait', side_effect=[True, False]), \
                patch.object(self.helper, 'click', return_value=True) as select, \
                patch.object(self.helper, 'press_key') as key:
            self.assertFalse(self.helper.sell_after_purchase(42, before, (400, 950), 0.85))
        select.assert_called_once_with(42, app.DEFAULT_SELL_POINT)
        key.assert_not_called()

    def test_ineffective_x_is_not_repeated_or_reported_sold(self):
        before, bought, _ = self.trade_frames()
        with patch.object(app, 'capture', return_value=bought), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'click', return_value=True), \
                patch.object(self.helper, 'press_key', return_value=True) as key, \
                patch.object(self.helper, 'save_trade_diagnostics'):
            self.assertFalse(self.helper.sell_after_purchase(42, before, (400, 950), 0.85))
        key.assert_called_once_with(42, 0x58, 'X')
        self.assertIn('未确认干员离开', self.helper.say.call_args.args[0])

    def test_x_sendinput_uses_x_key_and_scan_code(self):
        with patch.object(self.helper, 'wait', return_value=True):
            self.assertTrue(self.helper.press_key(42, 0x58, 'X'))
        self.assertEqual(self.events, [('key', 0x58, 0x2D, 0), ('key', 0x58, 0x2D, 2)])

    def test_x_message_input_uses_x_key_state_bits(self):
        self.helper.input_method = 'message'
        with patch.object(self.helper, 'wait', return_value=True):
            self.assertTrue(self.helper.press_key(42, 0x58, 'X'))
        sent = [c.args[:4] for c in self.win.SendMessageTimeoutW.call_args_list]
        self.assertEqual(sent, [(42, 0x0006, 1, 0), (42, 0x0100, 0x58, 0x002D0001),
                                (42, 0x0101, 0x58, 0xC02D0001)])

    def test_x_released_if_stopped_while_held(self):
        with patch.object(self.helper, 'wait', side_effect=lambda _: self.helper.stop() or False):
            self.assertFalse(self.helper.press_key(42, 0x58, 'X'))
        self.assertEqual(self.events, [('key', 0x58, 0x2D, 0), ('key', 0x58, 0x2D, 2)])

    def test_x_not_sent_after_focus_loss(self):
        self.win.GetForegroundWindow.return_value = 99
        with self.assertRaises(RuntimeError):
            self.helper.press_key(42, 0x58, 'X')
        self.win.SendInput.assert_not_called()

    def test_no_free_means_no_input(self):
        buy, refresh = self.run_shop([(0.5, (0, 0))])
        buy.assert_not_called()
        refresh.assert_not_called()
        self.assertIn('FREE', self.helper.say.call_args.args[0])

    def test_free_missing_does_not_block_purchase(self):
        buy, refresh = self.run_shop([(0.99, (0, 0)), (0.98, (400, 950)),
                                      (0.5, (0, 0)), (0.98, (400, 950))])
        buy.assert_called_once()
        refresh.assert_not_called()

    def test_unstable_card_means_no_purchase(self):
        for second in ((410, 950), (400, 960)):
            with self.subTest(second=second):
                self.helper.running.set()
                buy, _ = self.run_shop([(0.99, (0, 0)), (0.98, (400, 950)),
                                        (0.99, (0, 0)), (0.98, second)])
                buy.assert_not_called()

    def test_refresh_limit(self):
        buy, refresh = self.run_shop([(0.99, (0, 0)), (0.5, (400, 950))] * 3)
        self.assertEqual(refresh.call_count, 2)
        buy.assert_not_called()
        self.assertIn('2次', self.helper.say.call_args.args[0])

    def test_stop_during_purchase_confirmation(self):
        buy, refresh = self.run_shop([(0.99, (0, 0)), (0.98, (400, 950))],
                                      wait=[True, False])
        buy.assert_not_called()
        refresh.assert_not_called()

    def test_capture_failure_stops_run(self):
        with patch.object(app, 'game_window', return_value=42), \
                patch.object(app, 'capture', side_effect=RuntimeError('focus lost')), \
                patch.object(self.helper, 'wait', return_value=True):
            self.helper.run(0.85, 0.93, 2)
        self.assertFalse(self.helper.running.is_set())
        self.assertFalse(self.helper.busy)
        self.helper.say.assert_called_with('focus lost')
        self.win.SendInput.assert_not_called()

    def test_refresh_sends_d_down_up(self):
        with patch.object(app.time, 'sleep'):
            self.assertTrue(self.helper.refresh(42))
        self.assertEqual(self.events, [('key', 0x44, 0x20, 0), ('key', 0x44, 0x20, 2)])

    def test_refresh_releases_d_after_exception(self):
        with patch.object(app.time, 'sleep', side_effect=RuntimeError('interrupted')):
            with self.assertRaises(RuntimeError):
                self.helper.refresh(42)
        self.assertEqual(self.events[-1], ('key', 0x44, 0x20, 2))

    def test_maa_message_d_uses_target_hwnd_and_key_state_bits(self):
        self.helper.input_method = 'message'
        with patch.object(self.helper, 'wait', return_value=True):
            self.assertTrue(self.helper.refresh(42))
        sent = [c.args[:4] for c in self.win.SendMessageTimeoutW.call_args_list]
        self.assertEqual(sent, [(42, 0x0006, 1, 0),
                                (42, 0x0100, 0x44, 0x00200001),
                                (42, 0x0101, 0x44, 0xC0200001)])
        self.win.SendInput.assert_not_called()

    def test_maa_message_d_releases_after_stop(self):
        self.helper.input_method = 'message'
        with patch.object(self.helper, 'wait', side_effect=[True, False]):
            self.assertFalse(self.helper.refresh(42))
        self.assertEqual(self.win.SendMessageTimeoutW.call_args_list[-1].args[:4],
                         (42, 0x0101, 0x44, 0xC0200001))

    def test_message_timeout_does_not_claim_success(self):
        self.helper.input_method = 'message'
        self.win.SendMessageTimeoutW.return_value = 0
        with self.assertRaisesRegex(RuntimeError, '窗口消息发送失败'):
            self.helper.refresh(42)
        self.assertEqual(self.win.SendMessageTimeoutW.call_count, 1)
        self.win.SendInput.assert_not_called()

    def test_maa_message_double_click_uses_client_coordinates(self):
        self.helper.input_method = 'message'
        with patch.object(app, 'geometry', return_value=(100, 50, 840, 502)), \
                patch.object(self.helper, 'wait', return_value=True):
            self.assertTrue(self.helper.click(42, (400, 844), count=2))
        position = 200 | (422 << 16)
        self.win.SetCursorPos.assert_called_once_with(300, 472)
        self.assertEqual(self.win.PostMessageW.call_args_list,
                         [call(42, 0x0006, 1, 0), call(42, 0x0200, 0, position)] +
                         [call(42, 0x0201, 1, position), call(42, 0x0202, 0, position)] * 2)
        self.win.SendInput.assert_not_called()

    def test_no_shop_change_stops_after_three_d_attempts(self):
        image = Image.new('RGB', app.SIZE, 'gray')
        with patch.object(app, 'game_window', return_value=42), \
                patch.object(app, 'capture', return_value=image), \
                patch.object(app, 'find', return_value=(0.5, (400, 950))), \
                patch.object(app, 'find_free', return_value=(.99, (0, 0))), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'refresh', return_value=True) as refresh, \
                patch.object(Image.Image, 'save'):
            self.helper.run(0.85, 0.93, 200)
        self.assertEqual(refresh.call_args_list, [call(42)] * 3)
        self.assertFalse(self.helper.running.is_set())
        self.assertFalse(self.helper.busy)
        self.assertIn('已尝试3次', self.helper.say.call_args.args[0])
        self.assertEqual(self.helper.stats['refreshes'], 3)

    def test_changed_shop_allows_next_round(self):
        before = Image.new('RGB', app.SIZE, 'black')
        after = Image.new('RGB', app.SIZE, 'white')
        with patch.object(app, 'capture', return_value=after), \
                patch.object(self.helper, 'wait', return_value=True):
            self.assertTrue(self.helper.verify_refresh(42, before, 0.85))

    def test_double_click_exact_input_sequence(self):
        with patch.object(app, 'geometry', return_value=(100, 50, 1680, 1004)), \
                patch.object(app.time, 'sleep'), \
                patch.object(self.helper, 'wait', return_value=True):
            self.assertTrue(self.helper.click(42, (400, 845), count=2))
        self.win.SetCursorPos.assert_called_once_with(500, 895)
        self.assertEqual(self.events, [('mouse', 2), ('mouse', 4)] * 2)

    def test_stop_between_clicks_releases_button(self):
        with patch.object(app, 'geometry', return_value=(0, 0, 1680, 1004)), \
                patch.object(app.time, 'sleep', side_effect=lambda _: self.helper.stop()):
            self.assertFalse(self.helper.click(42, (400, 845), count=2))
        self.assertEqual(self.events, [('mouse', 2), ('mouse', 4)])

    def test_focus_loss_between_clicks(self):
        with patch.object(app, 'geometry', return_value=(0, 0, 1680, 1004)), \
                patch.object(app.time, 'sleep', side_effect=lambda _: setattr(
                    self.win.GetForegroundWindow, 'return_value', 99)):
            with self.assertRaises(RuntimeError):
                self.helper.click(42, (400, 845), count=2)
        self.assertEqual(self.events, [('mouse', 2), ('mouse', 4)])

    def test_no_input_after_stop(self):
        self.helper.stop()
        self.assertFalse(self.helper.refresh(42))
        self.assertFalse(self.helper.click(42, (400, 845), count=2))
        self.win.SendInput.assert_not_called()

    def test_no_input_when_game_not_foreground(self):
        self.win.GetForegroundWindow.return_value = 99
        for action in (lambda: self.helper.refresh(42),
                       lambda: self.helper.click(42, (400, 845), count=2)):
            with self.assertRaises(RuntimeError):
                action()
        self.win.SendInput.assert_not_called()

    def test_wait_detects_focus_loss(self):
        self.win.GetForegroundWindow.return_value = 99
        with self.assertRaises(RuntimeError):
            self.helper.wait(1)

    def test_wait_detects_minimized_game(self):
        self.win.IsIconic.return_value = True
        with self.assertRaises(RuntimeError):
            self.helper.wait(1)

    def test_startup_countdown_allows_switching_to_game(self):
        self.helper.active_handle = None
        self.win.GetForegroundWindow.return_value = 99
        self.assertTrue(self.helper.wait(0.001))

    def test_focus_monitor_stops_until_manually_resumed(self):
        self.win.GetForegroundWindow.return_value = 99
        self.helper.hotkeys()
        self.assertFalse(self.helper.running.is_set())
        self.win.GetForegroundWindow.return_value = 42
        self.helper.hotkeys()
        self.assertFalse(self.helper.running.is_set())

    def test_f8_is_edge_triggered(self):
        self.helper.toggle = Mock()
        self.win.GetAsyncKeyState.side_effect = lambda key: 0x8000 if key == 0x77 else 0
        self.helper.hotkeys()
        self.helper.hotkeys()
        self.helper.toggle.assert_called_once_with()
        self.win.GetAsyncKeyState.return_value = 0
        self.win.GetAsyncKeyState.side_effect = None
        self.helper.hotkeys()
        self.win.GetAsyncKeyState.side_effect = lambda key: 0x8000 if key == 0x77 else 0
        self.helper.hotkeys()
        self.assertEqual(self.helper.toggle.call_count, 2)

    def test_f8_pauses_running_helper(self):
        self.helper.toggle()
        self.assertFalse(self.helper.running.is_set())

    def test_f8_starts_worker_with_settings(self):
        self.helper.running.clear()
        self.helper.busy = False
        self.helper.delay = Mock(get=Mock(return_value='0.85'))
        self.helper.threshold = Mock(get=Mock(return_value='0.93'))
        self.helper.limit = Mock(get=Mock(return_value='200'))
        with patch.object(app.threading, 'Thread') as worker:
            self.helper.toggle()
        worker.assert_called_once_with(target=self.helper.run, args=(0.85, 0.93, 200), daemon=True)
        worker.return_value.start.assert_called_once()
        self.assertTrue(self.helper.running.is_set())

    def test_f9_stops(self):
        self.win.GetAsyncKeyState.side_effect = lambda key: 0x8000 if key == 0x78 else 0
        self.helper.hotkeys()
        self.assertFalse(self.helper.running.is_set())

    def test_close_waits_for_worker_to_release_inputs(self):
        self.helper.close()
        self.assertFalse(self.helper.running.is_set())
        self.helper.root.destroy.assert_not_called()
        callback = self.helper.root.after.call_args.args[1]
        self.helper.busy = False
        callback()
        self.helper.root.destroy.assert_called_once()


class RecognitionTests(unittest.TestCase):
    def test_real_opencv_finds_both_templates_in_shop_regions(self):
        rng = np.random.default_rng(123)
        pixels = rng.integers(0, 80, (1004, 1680, 3), dtype=np.uint8)
        for x, y, region in ((400, 940, (165, 900, 1438, 1004)),
                             (1500, 620, (1400, 580, 1680, 700))):
            image = Image.fromarray(pixels)
            template = app.gray(image.crop((x, y, x + 40, y + 20)))
            score, point = app.find(image, template, region)
            self.assertGreater(score, 0.99)
            self.assertEqual(point, (x + 20, y + 10))
            blank = Image.new('RGB', app.SIZE)
            self.assertLess(app.find(blank, template, region)[0], 0.93)


class SettingsCompatibilityTests(unittest.TestCase):
    def test_free_region_is_loaded_and_invalid_values_fall_back(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'helper_settings.json'
            path.write_text(json.dumps({'free_region': [1500, 615, 1660, 680]}), encoding='utf-8')
            with patch.object(app, 'BASE', Path(folder)):
                self.assertEqual(app.load_settings()['free_region'], (1500, 615, 1660, 680))
            path.write_text(json.dumps({'free_region': [0, 0, 2000, 20]}), encoding='utf-8')
            with patch.object(app, 'BASE', Path(folder)):
                self.assertEqual(app.load_settings()['free_region'], app.FREE_REGION)


if __name__ == '__main__':
    unittest.main(verbosity=2)
