"""Coin occlusion and main-loop integration with mocked Windows input."""
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np
from PIL import Image

import wuyou_helper as app
import test_coin_collection
import test_closed_loop
from item_automation import InventorySettings


class CoinOcclusionFlowTests(unittest.TestCase):
    setUp = test_coin_collection.CoinTests.setUp

    def scene(self, covered=False, empty=False):
        image = Image.new('RGB', app.SIZE, (90, 90, 90))
        if not empty:
            image.paste(Image.fromarray(self.pattern).convert('RGB'), (1029, 543))
            if covered:
                image.paste((35, 45, 70), (1050, 543, 1071, 587))
        return image

    def initialize(self):
        path = Path(__file__).parent/'resources/coin_default.png'
        self.pattern = cv2.imdecode(np.fromfile(path, dtype=np.uint8), 0)
        self.h.templates = {'coin': self.pattern}
        self.h.inventory_settings = InventorySettings(slots=[(1050, 565)])
        self.h.get_purchase_policy().observe(50, .99)

    def test_hidden_coin_is_grabbed_from_exposed_piece_and_balance_gain_confirmed(self):
        self.initialize()
        image, empty = self.scene(covered=True), self.scene(empty=True)
        amounts = iter([50, 51])
        def balance(*_, force=False):
            if not force:
                return None
            amount = next(amounts)
            self.h.get_purchase_policy().observe(amount, .99)
            return amount
        with patch.object(app, 'capture', side_effect=[image, image]+[empty]*10), \
                patch.object(self.h, 'wait', return_value=True), \
                patch.object(self.h, 'read_balance', side_effect=balance), \
                patch.object(self.h, 'drag', return_value=True) as drag:
            self.assertEqual(self.h.collect_coins(42), 1)
        self.assertLess(drag.call_args.args[1][0], 1050)
        self.assertEqual(drag.call_args.args[2], self.h.coin_target)

    def test_hidden_coin_without_balance_gain_is_not_counted_as_collected(self):
        self.initialize()
        image, empty = self.scene(covered=True), self.scene(empty=True)
        with patch.object(app, 'capture', side_effect=[image, image]+[empty]*5), \
                patch.object(self.h, 'wait', return_value=True), \
                patch.object(self.h, 'read_balance', return_value=50), \
                patch.object(self.h, 'drag', return_value=True) as drag:
            with self.assertRaisesRegex(RuntimeError, '未确认余额增加'):
                self.h.collect_coins(42)
        drag.assert_called_once()

    def test_unreadable_balance_prevents_a_partial_coin_drag(self):
        self.initialize()
        image = self.scene(covered=True)
        with patch.object(app, 'capture', return_value=image), \
                patch.object(self.h, 'wait', return_value=True), \
                patch.object(self.h, 'read_balance', return_value=None), \
                patch.object(self.h, 'drag') as drag:
            with self.assertRaisesRegex(RuntimeError, '可信余额'):
                self.h.collect_coins(42)
        drag.assert_not_called()

    def test_a_previously_seen_coin_is_not_forgotten_when_fully_occluded(self):
        self.initialize()
        self.h.coin_detection(self.scene(), self.pattern)
        with patch.object(app, 'capture', return_value=self.scene(empty=True)), \
                patch.object(self.h, 'wait', return_value=True), \
                patch.object(self.h, 'drag') as drag:
            with self.assertRaisesRegex(RuntimeError, '完全遮挡'):
                self.h.collect_coins(42)
        drag.assert_not_called()


class MainInventoryLoopTests(unittest.TestCase):
    setUp = test_closed_loop.ClosedLoopTests.setUp

    def test_inventory_cleanup_runs_before_trade_and_after_sale_before_coins(self):
        self.stop_after = 1
        self.h.item_automation = Mock()
        self.h.item_automation.process_inventory.side_effect = lambda *_: self.actions.append('inventory') or (0, 0)
        self.h.item_automation.find_purchase.return_value = None
        with patch.object(app, 'game_window', return_value=42), \
                patch.object(app, 'capture'), \
                patch.object(app, 'find', side_effect=test_closed_loop.shop_wuyou()):
            self.h.run(.85, .93, 200)
        self.assertEqual(self.actions, ['inventory', 'buy', 'sell', 'inventory', 'coins'])
        self.errors.assert_not_called()

    def test_consumable_purchase_path_never_calls_operator_sale(self):
        self.h.loop_enabled = False
        controller = self.h.item_automation = Mock()
        controller.process_inventory.return_value = (0, 0)
        controller.find_purchase.return_value = ('item', .99, (400, 950))
        controller.buy_and_use.return_value = True
        with patch.object(app, 'game_window', return_value=42), \
                patch.object(app, 'capture'), patch.object(app, 'find', return_value=(.2, (400, 950))):
            self.h.run(.85, .93, 200)
        controller.buy_and_use.assert_called_once()
        self.h.sell_after_purchase.assert_not_called()
        self.h.refresh.assert_not_called()
        self.errors.assert_not_called()

    def test_interrupted_inventory_processing_stops_without_search_or_input(self):
        self.h.item_automation = Mock()
        self.h.item_automation.process_inventory.return_value = None
        with patch.object(app, 'game_window', return_value=42), \
                patch.object(app, 'capture') as capture:
            self.h.run(.85, .93, 200)
        capture.assert_not_called()
        self.h.click.assert_not_called()
        self.h.refresh.assert_not_called()

    def test_budget_skipped_item_is_not_reported_as_bought(self):
        self.h.loop_enabled = False
        controller = self.h.item_automation = Mock()
        controller.process_inventory.return_value = (0, 0)
        controller.find_purchase.side_effect = [('item', .99, (400, 950)), None]
        controller.buy_and_use.return_value = 'skipped'
        self.h.refresh.side_effect = lambda *_: self.h.running.clear() or False
        with patch.object(app, 'game_window', return_value=42), \
                patch.object(app, 'capture'), \
                patch.object(app, 'find', return_value=(.2, (400, 950))), \
                patch.object(app, 'find_free', return_value=(.99, (1550, 630))):
            self.h.run(.85, .93, 200)
        self.h.refresh.assert_called_once()
        self.assertFalse(any('消耗品已购买' in call.args[0] for call in self.h.say.call_args_list))


if __name__ == '__main__':
    unittest.main()
