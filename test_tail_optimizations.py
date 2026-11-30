"""Reuse observations without weakening multi-frame checks or blocking input on PNGs."""
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from PIL import Image

import wuyou_helper as app
import test_coin_collection
import test_wuyou_helper
from diagnostic_writer import DiagnosticWriter
from runtime_timing import recommend_timing


class FrameReuseTests(unittest.TestCase):
    setUp = test_wuyou_helper.HelperTests.setUp

    def test_verified_shop_frame_is_consumed_once(self):
        image = Image.new('RGB', app.SIZE, 'gray')
        self.helper._shop_snapshot = (time.monotonic(), 42, image)
        with patch.object(app, 'capture', return_value='fresh') as capture:
            self.assertIs(self.helper.next_shop_frame(42), image)
            capture.assert_not_called()
            self.assertEqual(self.helper.next_shop_frame(42), 'fresh')
        capture.assert_called_once_with(42)

    def test_expired_or_different_window_frame_is_discarded(self):
        for stamp, handle in ((time.monotonic()-1, 42), (time.monotonic(), 99)):
            self.helper._shop_snapshot = (stamp, handle, 'stale')
            with patch.object(app, 'capture', return_value='fresh'):
                self.assertEqual(self.helper.next_shop_frame(42), 'fresh')

    def test_inventory_automation_invalidates_previous_shop_snapshot(self):
        self.helper.inventory_settings = Mock(enabled=True)
        self.helper._shop_snapshot = (time.monotonic(), 42, 'old')
        with patch.object(app, 'capture', return_value='fresh'):
            self.assertEqual(self.helper.next_shop_frame(42), 'fresh')

    def test_cached_shop_still_stops_on_focus_loss(self):
        self.helper._shop_snapshot = (time.monotonic(), 42, 'cached')
        self.win.GetForegroundWindow.return_value = 99
        with self.assertRaisesRegex(RuntimeError, '游戏不在前台'):
            self.helper.next_shop_frame(42)


class CoinReuseTests(unittest.TestCase):
    setUp = test_coin_collection.CoinTests.setUp

    def test_disappearance_frames_replace_five_extra_captures(self):
        point = (1050, 565)
        image = Image.new('RGB', app.SIZE, 'gray')
        matches = [(.99, point)]*2+[(.2, point)]*10
        with patch.object(app, 'capture', return_value=image) as capture, \
                patch.object(app, 'find_coin', side_effect=matches), \
                patch.object(self.h, 'wait', return_value=True), patch.object(self.h, 'drag', return_value=True):
            self.assertEqual(self.h.collect_coins(42), 1)
        # Initial detection + fresh confirmation + five absence frames. The same
        # five full pictures are then inspected for other coins, with no re-grab.
        self.assertEqual(capture.call_count, 7)

    def test_five_distinct_empty_observations_include_two_recent_sale_frames(self):
        seed = [Image.new('RGB', app.SIZE, (v, v, v)) for v in (20, 30)]
        self.h._coin_seed = (time.monotonic(), 42, seed)
        examined = []
        with patch.object(app, 'capture', return_value=Image.new('RGB', app.SIZE, 'gray')) as capture, \
                patch.object(app, 'find_coin', side_effect=lambda image, *_: examined.append(image) or (.2, None)), \
                patch.object(self.h, 'wait', return_value=True):
            self.assertEqual(self.h.collect_coins(42), 0)
        self.assertEqual(capture.call_count, 3)
        self.assertEqual(len(examined), 5)
        self.assertIs(examined[0], seed[0])
        self.assertIs(examined[1], seed[1])

    def test_new_coin_in_reused_frames_still_requires_fresh_confirmation(self):
        point = (1050, 565)
        old = Image.new('RGB', app.SIZE, 'black')
        new = Image.new('RGB', app.SIZE, 'gray')
        self.h._coin_seed = (time.monotonic(), 42, [old])
        examined = []
        values = iter([(.99, point)]*2+[(.2, point)]*10)
        def match(image, *_):
            examined.append(image)
            return next(values)
        with patch.object(app, 'capture', return_value=new), patch.object(app, 'find_coin', side_effect=match), \
                patch.object(self.h, 'wait', return_value=True), patch.object(self.h, 'drag', return_value=True):
            self.assertEqual(self.h.collect_coins(42), 1)
        self.assertIs(examined[0], old)
        self.assertIs(examined[1], new)

    def test_expired_or_mutated_inventory_never_reuses_sale_frames(self):
        from item_automation import InventorySettings
        old = Image.new('RGB', app.SIZE, 'black')
        for timestamp, handle, items in ((time.monotonic()-1, 42, False), (time.monotonic(), 99, False),
                                          (time.monotonic(), 42, True)):
            self.h._coin_seed = (timestamp, handle, [old, old])
            self.h.inventory_settings = InventorySettings(enabled=items)
            with patch.object(app, 'capture', return_value=old) as capture, \
                    patch.object(app, 'find_coin', return_value=(.2, None)), patch.object(self.h, 'wait', return_value=True):
                self.assertEqual(self.h.collect_coins(42), 0)
            self.assertEqual(capture.call_count, 5)


class DiagnosticTests(unittest.TestCase):
    def test_failures_are_saved_synchronously_even_with_a_background_writer(self):
        helper = app.Helper.__new__(app.Helper)
        helper.loop_enabled = True
        helper.diagnostic_writer = Mock()
        image = Image.new('RGB', (80, 60), 'blue')
        with tempfile.TemporaryDirectory() as directory, patch.object(app, 'BASE', Path(directory)):
            helper.save_trade_diagnostics(image, image, image, failed=True, evidence={'gone': False})
            evidence = next((Path(directory)/'diagnostics').glob('*_evidence.json'))
            self.assertFalse(json.loads(evidence.read_text())['gone'])
            self.assertEqual(len(list(evidence.parent.glob('*.png'))), 3)
        helper.diagnostic_writer.submit_latest.assert_not_called()

    def test_background_save_keeps_only_latest_pending_group(self):
        entered, release = threading.Event(), threading.Event()
        writes = []
        def write(images, _):
            writes.append(images)
            if len(writes) == 1:
                entered.set()
                release.wait(2)
        writer = DiagnosticWriter(Path(tempfile.gettempdir()))
        with patch('diagnostic_writer.write_diagnostics', side_effect=write):
            writer.submit_latest('trade', 'first')
            self.assertTrue(entered.wait(1))
            writer.submit_latest('coin', 'old')
            writer.submit_latest('coin', 'new')
            self.assertFalse(writer.flush(.01))
            release.set()
            self.assertTrue(writer.flush(2))
        self.assertEqual(writes, ['first', 'new'])

    def test_real_background_png_and_evidence_are_readable_after_flush(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            writer = DiagnosticWriter(folder)
            writer.submit_latest('trade', [(folder/'image.png', Image.new('RGB', (80, 60), 'blue'))],
                                 (folder/'evidence.json', {'gone': True}))
            self.assertTrue(writer.flush(2))
            self.assertEqual(Image.open(folder/'image.png').size, (80, 60))
            self.assertTrue(json.loads((folder/'evidence.json').read_text())['gone'])


class RecommendationTests(unittest.TestCase):
    def test_current_machine_budget_produces_10_percent_candidate(self):
        report = {'stages': {'capture': {'mean_ms': 70.279}, 'name_match': {'mean_ms': 2.358}, 'free_match': {'mean_ms': .98}}}
        self.assertEqual(recommend_timing(report, 4).dump(), dict(refresh_delay=.10, drag_duration=.11, action_wait_multiplier=.55))

    def test_slow_capture_increases_refresh_candidate(self):
        self.assertGreaterEqual(recommend_timing({'stages': {'capture': {'mean_ms': 200}}}).refresh_delay, .25)

    def test_invalid_statistics_use_fallback_instead_of_nan_settings(self):
        self.assertEqual(recommend_timing({'stages': {'capture': {'mean_ms': float('nan')}}}), recommend_timing())
