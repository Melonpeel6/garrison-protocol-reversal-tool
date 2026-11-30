"""Optional per-run, non-overlapping stage timings; no images or game input."""
from collections import defaultdict, deque
from functools import wraps
import math
from threading import Lock
from time import perf_counter


class PerformanceStats:
    def __init__(self):
        self.active = False
        self.lock = Lock()
        self.observer = None

    def set_observer(self, observer):
        with self.lock:
            self.observer = observer

    def start(self):
        with self.lock:
            self.values = defaultdict(lambda: deque(maxlen=256))
            self.totals = defaultdict(float)
            self.counts = defaultdict(int)
            self.started = perf_counter()
            self.active = True

    def measure(self, name):
        def decorate(function):
            @wraps(function)
            def measured(*args, **kwargs):
                if not self.active:
                    return function(*args, **kwargs)
                start = perf_counter()
                try:
                    return function(*args, **kwargs)
                finally:
                    elapsed = perf_counter()-start
                    with self.lock:
                        self.totals[name] += elapsed
                        self.counts[name] += 1
                        self.values[name].append(elapsed)
                        observer = self.observer
                    if observer is not None:
                        owner = args[0] if args else None
                        category = getattr(owner, '_wait_tag', 'fixed') if name == 'wait' else 'fixed'
                        requested = args[1] if name == 'wait' and len(args)>1 else None
                        observer.record_stage(name, start, start+elapsed, category, requested)
            return measured
        return decorate

    def finish(self):
        with self.lock:
            if not self.active:
                return None
            elapsed = perf_counter()-self.started
            self.active = False
            stages = {}
            for key, values in self.values.items():
                ordered = sorted(values)
                stages[key] = dict(count=self.counts[key], total_ms=round(self.totals[key]*1000, 3),
                                   mean_ms=round(self.totals[key]/self.counts[key]*1000, 3),
                                   p95_ms=round(ordered[math.ceil(len(ordered)*.95)-1]*1000, 3))
            return dict(elapsed_ms=round(elapsed*1000, 3), stages=stages,
                        other_ms=round(max(0., elapsed-sum(self.totals.values()))*1000, 3),
                        p95_window=256, startup_countdown_excluded=True)


PERFORMANCE = PerformanceStats()
