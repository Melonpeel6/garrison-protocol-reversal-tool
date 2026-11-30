"""A real 60-second window tested with controlled clocks, not minute-long sleeps."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from minute_calibration import MinuteCalibration
from runtime_timing import TimingSettings
from performance_stats import PerformanceStats
import wuyou_helper as app
import test_wuyou_helper


class Clock:
    def __init__(self): self.now = 0.
    def __call__(self): return self.now


class CalibrationTests(unittest.TestCase):
    def populated(self, capture=.07, coin=.014, input_time=.001):
        clock = Clock()
        meter = MinuteCalibration(clock, 'test-device')
        meter.start(TimingSettings(.4, .1, .6), 4)
        for index in range(60):
            start = index*.5
            meter.record_stage('capture', start, start+capture)
            meter.record_stage('name_match', start+capture, start+capture+.0025)
            meter.record_stage('coin_match', start+capture+.003, start+capture+.003+coin)
            meter.record_stage('input_send', start+capture+.004+coin, start+capture+.004+coin+input_time)
        for index in range(10):
            t = index*2.
            meter.record_action('refresh_ready', t, t+.5, True)
            meter.record_stage('wait', t, t+.4, 'refresh', .4)
            meter.record_stage('wait', t+.5, t+.8, 'scaled', .3)
            meter.record_stage('wait', t+1., t+1.1, 'drag', .1)
        for index in range(4):
            meter.record_action('drag', index*3., index*3.+.2, True)
            meter.record_action('key', index*3., index*3.+.03, True)
        for t in (5., 25.):
            meter.record_action('sale', t, t+1., True)
        clock.now = 1.
        meter.begin_trade()
        clock.now = 10.
        meter.cycle_completed(2)
        clock.now = 20.
        meter.begin_trade()
        clock.now = 30.
        meter.cycle_completed(2)
        return meter, clock

    def test_exact_window_finishes_at_safe_boundary_without_counting_overrun(self):
        meter, clock = self.populated()
        clock.now = 59.999
        self.assertIsNone(meter.finish_if_due())
        clock.now = 62.
        report = meter.finish_if_due()
        self.assertEqual(report['measured_seconds'], 60.)
        self.assertEqual(report['delivery_seconds'], 62.)
        self.assertEqual(report['completed_cycles'], 2)
        self.assertEqual(report['mean_round_seconds'], 15.)
        self.assertEqual(report['mean_operation_seconds'], 9.5)
        self.assertTrue(all(report['coverage'].values()))
        self.assertIsNotNone(report['projected_round_seconds'])
        self.assertEqual(meter.state, 'complete')
        self.assertIsNone(meter.finish_if_due())

    def test_different_device_costs_generate_different_parameters(self):
        fast, fast_clock = self.populated(.02, .005, .0002)
        slow, slow_clock = self.populated(.20, .04, .004)
        fast_clock.now = slow_clock.now = 61.
        a, b = fast.finish_if_due()['candidate'], slow.finish_if_due()['candidate']
        for key in a:
            self.assertGreater(b[key], a[key])

    def test_partial_measurement_preserves_previous_result(self):
        meter, clock = self.populated()
        meter.last_result = {'previous': True}
        clock.now = 23.
        report = meter.interrupt()
        self.assertFalse(report['complete'])
        self.assertEqual(report['measured_seconds'], 23.)
        self.assertIsNone(report['candidate'])
        self.assertEqual(meter.last_result, {'previous': True})

    def test_missing_drag_and_sale_samples_keep_those_settings(self):
        clock = Clock()
        meter = MinuteCalibration(clock, 'test')
        original = TimingSettings(.4, .65, 1.)
        meter.start(original)
        for i in range(20):
            meter.record_stage('capture', i, i+.07)
            meter.record_stage('name_match', i+.07, i+.072)
        for i in range(4):meter.record_action('refresh_ready', i*2, i*2+.5, True)
        clock.now = 60.
        report = meter.finish_if_due()
        self.assertLess(report['candidate']['refresh_delay'], .4)
        self.assertEqual(report['candidate']['drag_duration'], .65)
        self.assertEqual(report['candidate']['action_wait_multiplier'], 1.)
        self.assertFalse(report['coverage']['drag'])
        self.assertIsNone(report['projected_round_seconds'])

    def test_crossing_frame_is_clipped_but_excluded_from_average(self):
        clock = Clock()
        meter = MinuteCalibration(clock)
        meter.start(TimingSettings())
        meter.record_stage('capture', 59.95, 60.05)
        meter.record_stage('capture', 60.1, 60.2)
        clock.now = 60.1
        report = meter.finish_if_due()
        self.assertEqual(report['stages']['capture']['total_ms'], 50.)
        self.assertEqual(report['stages']['capture']['count'], 0)
        self.assertIsNone(report['candidate'])

    def test_cycle_crossing_window_is_not_counted_as_completed_within_minute(self):
        meter, clock = self.populated()
        clock.now = 61.
        meter.cycle_completed(2)
        self.assertEqual(meter.finish_if_due()['completed_cycles'], 2)

    def test_failures_do_not_recommend_more_aggressive_values(self):
        meter, clock = self.populated()
        meter.record_action('refresh_retry', 40, 41, False)
        clock.now = 61.
        report = meter.finish_if_due()
        for name, value in report['candidate'].items():
            self.assertGreaterEqual(value, report['current'][name])

    def test_profile_load_is_device_specific_and_rejects_corruption(self):
        meter, clock = self.populated()
        clock.now = 61.
        report = meter.finish_if_due()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'speed.json'
            path.write_text(json.dumps(report))
            self.assertTrue(MinuteCalibration(identity='test-device').load(path))
            self.assertFalse(MinuteCalibration(identity='other-device').load(path))
            del report['completed_cycles']
            path.write_text(json.dumps(report))
            self.assertFalse(MinuteCalibration(identity='test-device').load(path))

    def test_observer_measures_without_stopping_whole_run_profiler(self):
        clock = Clock()
        minute = MinuteCalibration(clock)
        minute.start(TimingSettings())
        profiler = PerformanceStats()
        profiler.start()
        profiler.set_observer(minute)
        with patch('performance_stats.perf_counter', side_effect=[1., 1.07]):
            profiler.measure('capture')(lambda: None)()
        profiler.set_observer(None)
        clock.now = 60.
        self.assertEqual(minute.finish_if_due()['stages']['capture']['mean_ms'], 70.)
        self.assertTrue(profiler.active)
        profiler.finish()


class CalibrationControllerTests(unittest.TestCase):
    setUp = test_wuyou_helper.HelperTests.setUp

    def test_filling_measured_values_does_not_save_or_start_input(self):
        self.helper.busy = False
        self.helper.preview = False
        self.helper.running.clear()
        self.helper.minute_calibration = MinuteCalibration()
        self.helper.minute_calibration.last_result = {'candidate': TimingSettings(.08, .09, .55).dump()}
        self.helper.delay, self.helper.drag_time, self.helper.action_multiplier = Mock(), Mock(), Mock()
        self.helper.fill_measured_speed()
        self.helper.delay.set.assert_called_once_with('0.08')
        self.helper.save_settings.assert_not_called()
        self.win.SendInput.assert_not_called()

    def test_request_arms_measurement_without_operating_the_game(self):
        self.helper.busy = False
        self.helper.running.clear()
        self.helper.continuous.get.return_value = self.helper.auto_sell.get.return_value = self.helper.auto_collect.get.return_value = True
        self.helper.minute_calibration = MinuteCalibration()
        self.helper.calibration_requested = threading.Event()
        self.helper.request_minute_calibration()
        self.assertTrue(self.helper.calibration_requested.is_set())
        self.assertEqual(self.helper.minute_calibration.state, 'idle')
        self.win.SendInput.assert_not_called()
