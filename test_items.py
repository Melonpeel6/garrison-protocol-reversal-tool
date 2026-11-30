"""Offline item rules, actions and partial-occlusion regressions. No real game input."""
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np
from PIL import Image

from item_targets import ItemLibrary, ItemTarget
from item_automation import InventorySettings, ItemAutomation
from inventory_vision import IconDetection, locate_icon, partial_icon
from purchase_policy import PurchasePolicy
import wuyou_helper as app


class ItemLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='garrison_items_')
        self.base = Path(self.temp.name).resolve()
        assert self.base.is_relative_to(Path(tempfile.gettempdir()).resolve())
        self.addCleanup(self.temp.cleanup)
        self.pattern = np.random.default_rng(42).integers(0, 255, (32, 42), np.uint8)

    def test_shop_and_inventory_templates_are_separate_and_persist(self):
        library = ItemLibrary(self.base)
        target = library.add('消耗品甲', 'consumable')
        library.replace(target.key, 'shop', self.pattern)
        library.replace(target.key, 'icon', 255-self.pattern)
        reloaded = ItemLibrary(self.base).targets[0]
        self.assertTrue(reloaded.can_buy)
        np.testing.assert_array_equal(reloaded.shop_template, self.pattern)
        np.testing.assert_array_equal(reloaded.icon_template, 255-self.pattern)

    def test_equipment_cannot_be_bought_even_if_manifest_says_buy(self):
        library = ItemLibrary(self.base)
        target = library.add('装备甲', 'equipment')
        target.buy_enabled = True
        library.replace(target.key, 'shop', self.pattern)
        self.assertFalse(target.can_buy)
        reloaded = ItemLibrary(self.base).targets[0]
        self.assertFalse(reloaded.can_buy)
        self.assertFalse(reloaded.buy_enabled)

    def test_replacing_or_removing_a_rule_keeps_old_images(self):
        library = ItemLibrary(self.base)
        target = library.add('消耗品', 'consumable')
        library.replace(target.key, 'icon', self.pattern)
        old = self.base/target.icon_filename
        data = old.read_bytes()
        library.replace(target.key, 'icon', 255-self.pattern)
        library.remove(target.key)
        self.assertEqual(old.read_bytes(), data)
        self.assertEqual(ItemLibrary(self.base).targets, [])

    def test_invalid_or_escaping_templates_fail_closed(self):
        manifest = {'targets': [{'id': 'x', 'name': 'x', 'kind': 'equipment', 'icon': '../coin.png'}]}
        (self.base/'item_targets.json').write_text(json.dumps(manifest), encoding='utf-8')
        library = ItemLibrary(self.base)
        self.assertTrue(library.load_error)
        self.assertFalse(library.targets)

    def test_unknown_type_is_rejected(self):
        with self.assertRaises(ValueError):
            ItemLibrary(self.base).add('未知', 'unknown')

    def test_duplicate_names_rejected(self):
        library = ItemLibrary(self.base)
        library.add('道具甲', 'consumable')
        with self.assertRaises(ValueError):
            library.add('道具甲', 'equipment')

    def test_shared_item_presets_initialize_an_empty_profile(self):
        presets = Path(__file__).parent/'resources/preset_templates'
        library = ItemLibrary(self.base, preset_path=presets)
        self.assertEqual([t.name for t in library.targets], ['见钱眼开玩偶', '炎国短刀'])
        self.assertTrue(library.targets[0].can_buy)
        self.assertFalse(library.targets[1].can_buy)
        self.assertTrue(all(t.icon_template is not None for t in library.targets))
        self.assertFalse(InventorySettings().enabled)

    def test_existing_item_profile_is_not_replaced_by_presets(self):
        library = ItemLibrary(self.base)
        target = library.add('自定义道具', 'consumable')
        target.enabled = False
        library.replace(target.key, 'icon', self.pattern)
        before = library.path.read_bytes()
        loaded = ItemLibrary(self.base, preset_path=Path(__file__).parent/'resources/preset_templates')
        self.assertEqual([t.name for t in loaded.targets], ['自定义道具'])
        self.assertFalse(loaded.targets[0].enabled)
        self.assertEqual(loaded.path.read_bytes(), before)

    def test_corrupt_existing_profile_is_preserved_instead_of_reseeded(self):
        path = self.base/'item_targets.json'
        path.write_text('{bad', encoding='utf-8')
        loaded = ItemLibrary(self.base, preset_path=Path(__file__).parent/'resources/preset_templates')
        self.assertTrue(loaded.load_error)
        self.assertEqual(path.read_text(encoding='utf-8'), '{bad')

    def test_settings_validate_regions_slots_and_destroy_destinations(self):
        settings = InventorySettings.load({'enabled': True, 'region': [200, 500, 1200, 630],
            'slots': [[300, 560], [9000, 0], [-1, 0]], 'discard_point': [1500, 930], 'destroy_mode': 'drag'})
        self.assertEqual(settings.slots, [(300, 560)])
        self.assertEqual(settings.discard_point, (1500, 930))
        self.assertEqual(InventorySettings.load(settings.dump()).dump(), settings.dump())
        self.assertIsNone(InventorySettings.load({'discard_point': [740, 480]}).discard_point)


class OcclusionVisionTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).parent/'resources/coin_default.png'
        self.template = cv2.imdecode(np.fromfile(path, dtype=np.uint8), 0)
        self.h, self.w = self.template.shape
        self.image = Image.new('RGB', (180, 140), (90, 90, 90))
        self.image.paste(Image.fromarray(self.template).convert('RGB'), (60, 40))
        self.center = (60+self.w/2, 40+self.h/2)
        self.region = (0, 0, 180, 140)

    def test_half_occlusion_locates_coin_and_grabs_visible_half(self):
        image = self.image.copy()
        image.paste((35, 45, 70), (60+self.w//2, 40, 60+self.w, 40+self.h))
        hit = locate_icon(image, self.template, self.region, [self.center])
        self.assertTrue(hit.partial)
        self.assertGreater(hit.score, .99)
        self.assertLess(abs(hit.center[0]-self.center[0]), 2)
        self.assertLess(hit.grab[0], self.center[0])

    def test_left_occlusion_grabs_exposed_right_side(self):
        image = self.image.copy()
        image.paste((35, 45, 70), (60, 40, 60+self.w//2, 40+self.h))
        hit = locate_icon(image, self.template, self.region, [self.center])
        self.assertTrue(hit.partial)
        self.assertGreater(hit.grab[0], self.center[0])

    def test_total_occlusion_is_not_fabricated_from_slot_coordinates(self):
        image = self.image.copy()
        image.paste((35, 45, 70), (60, 40, 60+self.w, 40+self.h))
        self.assertIsNone(partial_icon(image, self.template, self.region, [self.center]))
        self.assertLess(locate_icon(image, self.template, self.region, [self.center]).score, .9)

    def test_no_partial_search_without_a_known_slot(self):
        self.assertIsNone(partial_icon(self.image, self.template, self.region, []))

    def test_full_visible_icon_keeps_center_grab(self):
        hit = locate_icon(self.image, self.template, self.region)
        self.assertFalse(hit.partial)
        self.assertGreater(hit.score, .99)
        self.assertEqual(hit.grab, hit.center)

    def test_single_visible_patch_is_not_enough(self):
        image = Image.new('RGB', (180, 140), (35, 45, 70))
        patch = Image.fromarray(self.template[:18, :18]).convert('RGB')
        image.paste(patch, (60, 40))
        self.assertIsNone(partial_icon(image, self.template, self.region, [self.center]))


class ItemActionTests(unittest.TestCase):
    def setUp(self):
        self.pattern = np.random.default_rng(9).integers(0, 255, (32, 42), np.uint8)
        self.consume = ItemTarget('consume', '消耗品', 'consumable', shop_template=self.pattern, icon_template=self.pattern)
        self.gear = ItemTarget('gear', '装备', 'equipment', buy_enabled=False, icon_template=self.pattern)
        self.h = SimpleNamespace(running=threading.Event(), coin_target=(744, 481), coin_target_confirmed=True, current_phase='idle',
            wait=Mock(return_value=True), drag=Mock(return_value=True), click=Mock(return_value=True),
            press_key=Mock(return_value=True), read_balance=Mock(return_value=60),
            say=Mock(), save_coin_diagnostics=Mock())
        self.h.running.set()
        self.policy = PurchasePolicy()
        self.policy.observe(60, .99)
        self.h.get_purchase_policy = lambda: self.policy
        self.library = Mock(enabled=Mock(return_value=[self.consume]))
        self.library.load_error = ''
        self.settings = InventorySettings(enabled=True)
        self.capture = Mock(return_value=Image.new('RGB', app.SIZE, 'gray'))
        self.match = Mock(return_value=(.99, (400, 950)))
        self.controller = ItemAutomation(self.h, self.library, self.settings, self.capture, self.match, Mock(return_value=30))
        self.hit = IconDetection(.99, (1050, 565), (1050, 565))
        self.absent = IconDetection(.2, None, None)

    def process_one(self, target, stable=None):
        self.library.enabled.return_value = [target]
        with patch.object(self.controller, 'find_inventory', side_effect=[(target, self.hit)]+[None]*5), \
                patch.object(self.controller, 'detect', side_effect=[stable or self.hit]+[self.absent]*5):
            return self.controller.process_inventory(42)

    def test_consumable_is_dragged_to_coin_target_without_x(self):
        self.assertEqual(self.process_one(self.consume), (1, 0))
        self.h.drag.assert_called_once_with(42, self.hit.grab, self.h.coin_target)
        self.h.press_key.assert_not_called()
        self.assertIn(self.consume.key, self.controller.last_used)

    def test_equipment_selected_before_one_x(self):
        actions = []
        self.h.click.side_effect = lambda *_: actions.append('select') or True
        self.h.press_key.side_effect = lambda *_: actions.append('X') or True
        self.assertEqual(self.process_one(self.gear), (0, 1))
        self.assertEqual(actions, ['select', 'X'])
        self.h.drag.assert_not_called()

    def test_drag_destroy_uses_only_the_configured_destination(self):
        self.settings.destroy_mode = 'drag'
        self.settings.discard_point = (1580, 930)
        self.assertEqual(self.process_one(self.gear), (0, 1))
        self.h.drag.assert_called_once_with(42, self.hit.grab, (1580, 930))
        self.h.press_key.assert_not_called()

    def test_occluded_equipment_never_uses_x(self):
        hidden = IconDetection(.99, (1050, 565), (1037, 553), True)
        with self.assertRaisesRegex(RuntimeError, '已禁止按 X'):
            self.process_one(self.gear, hidden)
        self.h.click.assert_not_called()
        self.h.press_key.assert_not_called()

    def test_occluded_equipment_can_use_the_configured_drag_fallback(self):
        self.settings.discard_point = (1580, 930)
        hidden = IconDetection(.99, (1050, 565), (1037, 553), True)
        self.assertEqual(self.process_one(self.gear, hidden), (0, 1))
        self.h.drag.assert_called_once_with(42, hidden.grab, (1580, 930))
        self.h.press_key.assert_not_called()

    def test_icon_remaining_after_operation_pauses_without_repeating_x(self):
        self.library.enabled.return_value = [self.gear]
        with patch.object(self.controller, 'find_inventory', return_value=(self.gear, self.hit)), \
                patch.object(self.controller, 'detect', return_value=self.hit):
            with self.assertRaisesRegex(RuntimeError, '未重复操作'):
                self.controller.process_inventory(42)
        self.h.press_key.assert_called_once()

    def test_unknown_objects_do_not_get_destroyed(self):
        with patch.object(self.controller, 'find_inventory', return_value=None):
            self.assertEqual(self.controller.process_inventory(42), (0, 0))
        self.h.press_key.assert_not_called()
        self.h.drag.assert_not_called()

    def test_stop_after_equipment_selection_prevents_x(self):
        self.library.enabled.return_value = [self.gear]
        self.h.wait.side_effect = [True, False]
        with patch.object(self.controller, 'find_inventory', return_value=(self.gear, self.hit)), \
                patch.object(self.controller, 'detect', return_value=self.hit):
            self.assertIsNone(self.controller.process_inventory(42))
        self.h.press_key.assert_not_called()

    def test_equipment_is_never_selected_as_a_shop_purchase(self):
        self.gear.shop_template = self.pattern
        self.gear.buy_enabled = True
        self.library.enabled.return_value = [self.gear]
        self.assertIsNone(self.controller.find_purchase(self.capture(), .93))
        self.match.assert_not_called()

    def test_low_funds_block_optional_consumable_purchases(self):
        self.policy.observe(19, .99)
        self.assertIsNone(self.controller.find_purchase(self.capture(), .93))
        self.match.assert_not_called()

    def test_buy_uses_double_click_then_confirms_that_specific_consumable(self):
        def processed(_):
            self.controller.last_used = {self.consume.key}
            return 1, 0
        with patch.object(self.controller, 'process_inventory', side_effect=processed):
            self.assertTrue(self.controller.buy_and_use(42, (self.consume, .99, (400, 950)), .85, .93))
        self.h.click.assert_called_once_with(42, (400, 845), count=2)
        self.h.press_key.assert_not_called()

    def test_a_different_consumable_does_not_confirm_the_purchased_one(self):
        def processed(_):
            self.controller.last_used = {'different'}
            return 1, 0
        with patch.object(self.controller, 'process_inventory', side_effect=processed):
            with self.assertRaisesRegex(RuntimeError, '未确认使用'):
                self.controller.buy_and_use(42, (self.consume, .99, (400, 950)), .85, .93)

    def test_balance_drop_before_click_skips_purchase(self):
        def balance(*_, **kwargs):
            self.policy.observe(19, .99)
            return 19
        self.h.read_balance.side_effect = balance
        result = self.controller.buy_and_use(42, (self.consume, .99, (400, 950)), .85, .93)
        self.assertEqual(result, 'skipped')
        self.h.click.assert_not_called()

    def test_missing_icon_or_destroy_point_is_reported_before_start(self):
        self.consume.icon_template = None
        with self.assertRaisesRegex(ValueError, '栏中的图标'):
            self.controller.validate()
        self.library.enabled.return_value = [self.gear]
        self.settings.destroy_mode = 'drag'
        with self.assertRaisesRegex(ValueError, '销毁位置'):
            self.controller.validate()

    def test_conflicting_consumable_and_equipment_rules_do_not_choose_a_route(self):
        self.library.enabled.return_value = [self.consume, self.gear]
        with patch.object(self.controller, 'detect', return_value=self.hit):
            with self.assertRaisesRegex(RuntimeError, '同时匹配'):
                self.controller.find_inventory(self.capture())

    def test_weaker_equipment_match_cannot_override_a_stronger_consumable(self):
        self.library.enabled.return_value = [self.consume, self.gear]
        weak = IconDetection(.91, self.hit.center, self.hit.grab)
        with patch.object(self.controller, 'detect', side_effect=[self.hit, weak]):
            target, _ = self.controller.find_inventory(self.capture())
        self.assertIs(target, self.consume)

    def test_consumables_require_a_confirmed_target_point(self):
        self.h.coin_target_confirmed = False
        with self.assertRaisesRegex(ValueError, '目标干员位置'):
            self.controller.validate()


if __name__ == '__main__':
    unittest.main()
