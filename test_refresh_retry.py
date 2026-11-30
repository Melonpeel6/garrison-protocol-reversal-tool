"""Refresh recovery tests: all screenshots and keyboard events are mocked."""
import unittest
from unittest.mock import call, patch

from PIL import Image

import wuyou_helper as app
import test_wuyou_helper


class RefreshRetryTests(unittest.TestCase):
    setUp = test_wuyou_helper.HelperTests.setUp

    def test_retry_success_continues_to_buy_without_another_refresh(self):
        image = Image.new('RGB', app.SIZE, 'black')
        with patch.object(app, 'game_window', return_value=42), \
                patch.object(app, 'capture', return_value=image), \
                patch.object(app, 'shop_change', side_effect=[0, 0, 30]), \
                patch.object(app, 'find', side_effect=[(.5, (400, 950))]*4+[(.98, (400, 950))]*2), \
                patch.object(app, 'find_free', return_value=(.99, (1550, 630))), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'refresh', return_value=True) as refresh, \
                patch.object(self.helper, 'click', return_value=True) as buy:
            self.helper.run(.85, .93, 200)
        self.assertEqual(refresh.call_args_list, [call(42)] * 2)
        buy.assert_called_once_with(42, (400, 845), count=2)
        self.assertEqual(self.helper.stats['refreshes'], 2)

    def test_second_d_succeeds_and_returns_to_shop_scan(self):
        before = Image.new('RGB', app.SIZE, 'black')
        after = Image.new('RGB', app.SIZE, 'white')
        with patch.object(app, 'capture', side_effect=[before, before, after]), \
                patch.object(app, 'find_free', return_value=(.99, (0, 0))), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'refresh', return_value=True) as retry:
            self.assertTrue(self.helper.verify_refresh(42, before, .85))
        retry.assert_called_once_with(42)
        self.assertEqual(self.helper.refresh_attempts, 2)
        self.assertTrue(self.helper.running.is_set())

    def test_third_d_succeeds(self):
        before = Image.new('RGB', app.SIZE, 'black')
        after = Image.new('RGB', app.SIZE, 'white')
        with patch.object(app, 'capture', side_effect=[before] * 4 + [after]), \
                patch.object(app, 'find_free', return_value=(.99, (0, 0))), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'refresh', return_value=True) as retry:
            self.assertTrue(self.helper.verify_refresh(42, before, .85))
        self.assertEqual(retry.call_args_list, [call(42)] * 2)
        self.assertEqual(self.helper.refresh_attempts, 3)

    def test_late_frame_prevents_unnecessary_retry(self):
        before = Image.new('RGB', app.SIZE, 'black')
        after = Image.new('RGB', app.SIZE, 'white')
        with patch.object(app, 'capture', side_effect=[before, after]), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'refresh') as retry:
            self.assertTrue(self.helper.verify_refresh(42, before, .85))
        retry.assert_not_called()
        self.assertEqual(self.helper.refresh_attempts, 1)

    def test_free_disappears_before_retry(self):
        before = Image.new('RGB', app.SIZE, 'black')
        with patch.object(app, 'capture', return_value=before), \
                patch.object(app, 'find_free', return_value=(.5, (0, 0))), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'refresh') as retry:
            with self.assertRaisesRegex(RuntimeError, '未发送 D'):
                self.helper.verify_refresh(42, before, .85)
        retry.assert_not_called()

    def test_retry_uses_independent_free_threshold(self):
        before = Image.new('RGB', app.SIZE, 'black')
        with patch.object(app, 'capture', return_value=before), \
                patch.object(app, 'find_free', return_value=(.926, (0, 0))), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'refresh') as retry:
            with patch.object(Image.Image, 'save'):
                with self.assertRaisesRegex(RuntimeError, '已尝试3次'):
                    self.helper.verify_refresh(42, before, .85)
        self.assertEqual(retry.call_count, 2)

    def test_stop_during_late_wait_prevents_retry(self):
        before = Image.new('RGB', app.SIZE, 'black')
        def wait(seconds):
            if seconds == .6:
                self.helper.running.clear()
                return False
            return True
        with patch.object(app, 'capture', return_value=before), \
                patch.object(self.helper, 'wait', side_effect=wait), \
                patch.object(self.helper, 'refresh') as retry:
            self.assertFalse(self.helper.verify_refresh(42, before, .85))
        retry.assert_not_called()

    def test_foreground_loss_prevents_retry_input(self):
        before = Image.new('RGB', app.SIZE, 'black')
        self.win.GetForegroundWindow.return_value = 99
        with patch.object(app, 'capture', return_value=before), \
                patch.object(app, 'find_free', return_value=(.99, (0, 0))), \
                patch.object(self.helper, 'wait', return_value=True):
            with self.assertRaisesRegex(RuntimeError, '游戏不在前台'):
                self.helper.verify_refresh(42, before, .85)
        self.win.SendInput.assert_not_called()

    def test_remaining_run_limit_caps_attempts(self):
        before = Image.new('RGB', app.SIZE, 'black')
        with patch.object(app, 'game_window', return_value=42), \
                patch.object(app, 'capture', return_value=before), \
                patch.object(app, 'find', return_value=(.5, (400, 950))), \
                patch.object(app, 'find_free', return_value=(.99, (0, 0))), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'refresh', return_value=True) as refresh, \
                patch.object(Image.Image, 'save'):
            self.helper.run(.85, .93, 2)
        self.assertEqual(refresh.call_args_list, [call(42)] * 2)
        self.assertEqual(self.helper.stats['refreshes'], 2)
        self.assertIn('已尝试2次', self.helper.say.call_args.args[0])

    def test_single_d_diagnostic_does_not_retry(self):
        before = Image.new('RGB', app.SIZE, 'black')
        with patch.object(app, 'capture', return_value=before), \
                patch.object(self.helper, 'wait', return_value=True), \
                patch.object(self.helper, 'refresh') as retry, \
                patch.object(Image.Image, 'save'):
            with self.assertRaisesRegex(RuntimeError, '已尝试1次'):
                self.helper.verify_refresh(42, before, .85, max_attempts=1)
        retry.assert_not_called()


if __name__ == '__main__':
    unittest.main()
