"""User timing boundaries and real input scheduling; Windows input is mocked."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

import wuyou_helper as app
import test_coin_collection as coin_tests
import test_wuyou_helper as helper_tests
from runtime_timing import TimingSettings


class TimingTests(unittest.TestCase):
    def test_defaults_preserve_previous_pacing(self):
        self.assertEqual(TimingSettings().dump(), dict(refresh_delay=.85, drag_duration=.65, action_wait_multiplier=1.))

    def test_minimum_and_maximum_values_roundtrip(self):
        for settings in (TimingSettings(.01, .01, .01), TimingSettings(10, 5, 3)):
            self.assertEqual(TimingSettings.load(json.loads(json.dumps(settings.dump()))), settings)

    def test_invalid_values_are_rejected_in_every_control(self):
        for field, upper in [('refresh_delay', 10), ('drag_duration', 5), ('action_wait_multiplier', 3)]:
            for value in (0, -.01, .009, upper+.01, float('nan'), float('inf'), '0.01', True, None):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    TimingSettings(**{field: value})

    def test_loading_invalid_setting_preserves_other_valid_controls(self):
        settings = TimingSettings.load(dict(refresh_delay=0, drag_duration=.01, action_wait_multiplier=.2))
        self.assertEqual(settings, TimingSettings(.85, .01, .2))


class HelperSpeedTests(unittest.TestCase):
    setUp = helper_tests.HelperTests.setUp

    def speed_fields(self, refresh='.01', drag='.01', multiplier='.01'):
        self.helper.delay = Mock(get=Mock(return_value=refresh))
        self.helper.drag_time = Mock(get=Mock(return_value=drag))
        self.helper.action_multiplier = Mock(get=Mock(return_value=multiplier))

    def test_f8_accepts_point_zero_one_and_saves_before_start(self):
        h = self.helper
        self.speed_fields()
        h.threshold = Mock(get=Mock(return_value='.93'))
        h.limit = Mock(get=Mock(return_value='200'))
        h.running.clear()
        h.busy = False
        with patch.object(app.threading, 'Thread') as thread:
            h.toggle()
        self.assertEqual(h.timing, TimingSettings(.01, .01, .01))
        self.assertEqual(thread.call_args.kwargs['args'], (.01, .93, 200))
        h.save_settings.assert_called_once()
        thread.return_value.start.assert_called_once()

    def test_invalid_ui_does_not_change_applied_speed_or_start(self):
        self.speed_fields(drag='nan')
        self.helper.timing = TimingSettings()
        self.assertFalse(self.helper.sync_timing_settings(save=True))
        self.assertEqual(self.helper.timing, TimingSettings())
        self.helper.save_settings.assert_not_called()

    def test_action_wait_multiplier_reduces_click_and_key_holds(self):
        self.helper.timing = TimingSettings(.01, .01, .01)
        with patch.object(app, 'geometry', return_value=(0, 0, 1680, 1004)), \
                patch.object(self.helper, 'wait', return_value=True) as wait:
            self.assertTrue(self.helper.click(42, (400, 800), count=2))
            self.assertTrue(self.helper.refresh(42))
        for actual, expected in zip([c.args[0] for c in wait.call_args_list], [.0005, .0008, .0005, .0005]):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual(wait.call_count, 4)

    def test_refresh_wait_is_independent_of_action_multiplier(self):
        self.helper.timing = TimingSettings(.01, .01, .01)
        before = Image.new('RGB', app.SIZE, 'black')
        after = Image.new('RGB', app.SIZE, 'white')
        with patch.object(app, 'capture', return_value=after), \
                patch.object(self.helper, 'wait', return_value=True) as wait:
            self.assertTrue(self.helper.verify_refresh(42, before, .01))
        wait.assert_called_once_with(.01)

    def test_wait_uses_remaining_time_instead_of_old_25ms_floor(self):
        with patch.object(app.time, 'monotonic', side_effect=[1, 1.001, 1.002, 1.011]), \
                patch.object(app.time, 'sleep') as sleep:
            self.assertTrue(self.helper.wait(.01))
        self.assertAlmostEqual(sleep.call_args.args[0], .008)

    def test_speed_settings_are_persisted_without_changing_personal_points(self):
        h = self.helper
        self.speed_fields()
        self.assertTrue(h.sync_timing_settings())
        h.money_region = (1540, 733, 1607, 775)
        with tempfile.TemporaryDirectory() as folder, patch.object(app, 'BASE', Path(folder)):
            app.Helper.save_settings(h)
            data = app.load_settings()
        self.assertEqual(TimingSettings.load(data), TimingSettings(.01, .01, .01))
        self.assertEqual(tuple(data['sell_point']), h.sell_point)
        self.assertEqual(tuple(data['coin_target']), h.coin_target)

    def test_item_waits_share_the_applied_multiplier(self):
        from item_automation import ItemAutomation
        h = self.helper
        h.timing = TimingSettings(.01, .01, .01)
        controller = ItemAutomation.__new__(ItemAutomation)
        controller.h = h
        with patch.object(h, 'wait', return_value=True) as wait:
            self.assertTrue(controller.wait_action(.6))
        wait.assert_called_once_with(.006)


class DragSpeedTests(unittest.TestCase):
    setUp = coin_tests.CoinTests.setUp

    def test_configured_10ms_drag_has_no_fixed_settle_floor(self):
        self.h.timing = TimingSettings(.01, .01, .01)
        with patch.object(app, 'geometry', return_value=(0, 0, 1680, 1004)), \
                patch.object(self.h, 'wait', return_value=True) as wait:
            self.assertTrue(self.h.drag(42, (1050, 565), (745, 475)))
        self.assertEqual([event[1] for event in self.events], [0xC001, 2, 0xC001, 0xC001, 4])
        self.assertTrue(all(c.args[0] < .011 for c in wait.call_args_list))
        self.assertLess(wait.call_args_list[0].args[0], .001)

    def test_explicit_duration_overrides_saved_duration(self):
        self.h.timing = TimingSettings(.01, .01, .01)
        with patch.object(app, 'geometry', return_value=(0, 0, 1680, 1004)), \
                patch.object(self.h, 'wait', return_value=True):
            self.assertTrue(self.h.drag(42, (1050, 565), (745, 475), duration=.65))
        self.assertEqual(len(self.events), 29)

    def test_fast_drag_releases_when_stopped_while_held(self):
        self.h.timing = TimingSettings(.01, .01, .01)
        def wait(_):
            if len(self.events) >= 2:
                self.h.running.clear()
                return False
            return True
        with patch.object(app, 'geometry', return_value=(0, 0, 1680, 1004)), \
                patch.object(self.h, 'wait', side_effect=wait):
            self.assertFalse(self.h.drag(42, (1050, 565), (745, 475)))
        self.assertEqual(self.events[-1][1], 4)


if __name__ == '__main__':
    unittest.main()
