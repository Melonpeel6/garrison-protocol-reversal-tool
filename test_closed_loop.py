"""Exercise multiple complete cycles without sending game input."""
import threading
import unittest
import numpy as np
from unittest.mock import Mock, patch

import wuyou_helper as app
from operator_targets import OperatorTarget


def shop_empty():
    return [(0.4, (400, 950))]*3


def shop_wuyou():
    return [(0.98, (400, 950)), (0.98, (400, 950))]


class ClosedLoopTests(unittest.TestCase):
    def setUp(self):
        self.h = app.Helper.__new__(app.Helper)
        self.h.running = threading.Event()
        self.h.running.set()
        self.h.active_handle = None
        self.h.busy = True
        self.h.sell_enabled = self.h.collect_enabled = self.h.loop_enabled = True
        self.h.templates = {'free': object(), 'wuyou': object(), 'coin': object()}
        self.h.active_targets = [OperatorTarget('legacy_wuyou', '乌有', 'wuyou.png',
                                                template=np.zeros((20, 40), dtype=np.uint8))]
        self.h.say = Mock()
        self.h.save_free_diagnostics = Mock()
        self.actions = []
        self.h.refresh = Mock(side_effect=lambda *_: self.actions.append('D') or True)
        self.h.verify_refresh = Mock(return_value=True)
        self.h.click = Mock(side_effect=lambda *_a, **_k: self.actions.append('buy') or True)
        self.h.sell_after_purchase = Mock(side_effect=lambda *_a, **_k: self.actions.append('sell') or True)
        self.h.collect_coins = Mock(side_effect=lambda *_: self.actions.append('coins') or 2)
        self.stop_after = 2

        def wait(seconds):
            return True

        self.h.wait = Mock(side_effect=wait)
        def say(text):
            if text.startswith('闭环完成') and self.h.collect_coins.call_count >= self.stop_after:
                self.h.running.clear()
        self.h.say.side_effect = say
        self.error_patch = patch.object(app.logger, 'exception')
        self.errors = self.error_patch.start()
        self.addCleanup(self.error_patch.stop)
        motion = patch('shop_recognition.name_motion', return_value=0.)
        motion.start()
        self.addCleanup(motion.stop)

    def run_loop(self, matches, limit=200, expect_error=False, free_score=.99):
        with patch.object(app, 'game_window', return_value=42), \
                patch.object(app, 'capture'), \
                patch.object(app, 'find', side_effect=matches), \
                patch.object(app, 'find_free', return_value=(free_score, (1550, 630))):
            self.h.run(0.85, 0.93, limit)
        self.assertFalse(self.h.running.is_set())
        self.assertFalse(self.h.busy)
        self.assertIsNone(self.h.active_handle)
        if not expect_error:
            self.errors.assert_not_called()

    def test_two_complete_cycles_resume_refresh_and_stop_on_user_signal(self):
        self.run_loop(shop_empty()+shop_wuyou()+shop_empty()+shop_wuyou())
        self.assertEqual(self.actions, ['D', 'buy', 'sell', 'coins', 'D', 'buy', 'sell', 'coins'])
        self.assertIn('闭环完成2轮', self.h.say.call_args.args[0])
        self.assertIn('累计收取4处金币', self.h.say.call_args.args[0])
        self.assertEqual(sum(c.args == (2,) for c in self.h.wait.call_args_list), 1)

    def test_another_wuyou_in_current_shop_is_bought_without_extra_refresh(self):
        self.run_loop(shop_wuyou()+shop_wuyou())
        self.assertEqual(self.actions, ['buy', 'sell', 'coins', 'buy', 'sell', 'coins'])
        self.h.refresh.assert_not_called()

    def test_free_checked_again_before_next_cycle(self):
        self.run_loop(shop_wuyou()+shop_empty(), expect_error=True, free_score=.5)
        self.assertEqual(self.actions, ['buy', 'sell', 'coins'])
        self.assertIn('FREE', self.h.say.call_args.args[0])

    def test_unconfirmed_sale_stops_without_collecting_or_starting_next_cycle(self):
        self.h.sell_after_purchase.side_effect = None
        self.h.sell_after_purchase.return_value = False
        self.run_loop(shop_wuyou())
        self.h.click.assert_called_once()
        self.h.collect_coins.assert_not_called()
        self.h.refresh.assert_not_called()

    def test_collection_error_does_not_start_next_cycle(self):
        self.h.collect_coins.side_effect = RuntimeError('coin drag not confirmed')
        self.run_loop(shop_wuyou(), expect_error=True)
        self.h.click.assert_called_once()
        self.h.refresh.assert_not_called()
        self.h.say.assert_called_with('coin drag not confirmed')

    def test_no_ground_coins_still_continues_after_confirmed_sale(self):
        self.h.collect_coins.side_effect = None
        self.h.collect_coins.return_value = 0
        self.run_loop(shop_wuyou()+shop_wuyou())
        self.assertEqual(self.h.click.call_count, 2)
        self.h.refresh.assert_not_called()
        self.assertIn('闭环完成2轮', self.h.say.call_args.args[0])

    def test_interrupted_collection_does_not_start_next_cycle(self):
        self.h.collect_coins.side_effect = None
        self.h.collect_coins.return_value = None
        self.run_loop(shop_wuyou())
        self.h.click.assert_called_once()
        self.h.refresh.assert_not_called()

    def test_refresh_budget_is_shared_across_cycles(self):
        self.stop_after = 100
        self.run_loop(shop_empty()+shop_wuyou()+shop_empty()+shop_wuyou()+shop_empty(), limit=2)
        self.assertEqual(self.h.refresh.call_count, 2)
        self.assertEqual(self.h.click.call_count, 2)
        self.assertIn('已刷新2次', self.h.say.call_args.args[0])


if __name__ == '__main__':
    unittest.main(verbosity=2)
