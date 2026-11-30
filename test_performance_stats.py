import unittest
from unittest.mock import patch
from performance_stats import PerformanceStats


class PerformanceTests(unittest.TestCase):
    def test_components_sum_to_total_without_counting_startup_or_previous_run(self):
        stats = PerformanceStats()
        capture = stats.measure('capture')(lambda: 'image')
        wait = stats.measure('wait')(lambda: True)
        with patch('performance_stats.perf_counter', side_effect=[10., 10., 10.08, 10.08, 10.28, 10.30]):
            stats.start()
            self.assertEqual(capture(), 'image')
            self.assertTrue(wait())
            report = stats.finish()
        self.assertEqual(report['elapsed_ms'], 300.)
        self.assertEqual(report['stages']['capture']['total_ms'], 80.)
        self.assertEqual(report['stages']['wait']['total_ms'], 200.)
        self.assertEqual(report['other_ms'], 20.)
        stats.start()
        self.assertEqual(stats.finish()['stages'], {})

    def test_exception_is_recorded_without_swallowing_input_failure(self):
        stats = PerformanceStats()
        @stats.measure('input_send')
        def fail():
            raise RuntimeError('input failed')
        stats.start()
        with self.assertRaisesRegex(RuntimeError, 'input failed'):
            fail()
        self.assertEqual(stats.finish()['stages']['input_send']['count'], 1)

    def test_idle_calls_have_no_timer_overhead_or_records(self):
        stats = PerformanceStats()
        with patch('performance_stats.perf_counter') as timer:
            self.assertEqual(stats.measure('capture')(lambda: 42)(), 42)
        timer.assert_not_called()
