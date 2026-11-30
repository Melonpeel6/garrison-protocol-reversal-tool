"""A bounded, passive 60-second measurement and per-device timing estimate."""
from collections import defaultdict, deque
from functools import wraps
import hashlib
import json
import math
import platform
from pathlib import Path
from threading import Lock
from time import perf_counter

from runtime_timing import TimingSettings


def device_id():
    identity = '|'.join((platform.node(), platform.machine(), platform.processor()))
    return hashlib.sha256(identity.encode('utf-8')).hexdigest()[:16]


def _up(value, step=.01):
    return round(math.ceil((value-1e-10)/step)*step, 4)


class MinuteCalibration:
    def __init__(self, clock=perf_counter, identity=None):
        self.clock = clock
        self.identity = identity or device_id()
        self.lock = Lock()
        self.state = 'idle'
        self.last_result = None

    def start(self, settings, target_count=1):
        with self.lock:
            self.started = self.clock()
            self.deadline = self.started+60.
            self.settings = settings
            self.target_count = max(1, target_count)
            self.totals = defaultdict(float)
            self.counts = defaultdict(int)
            self.sums = defaultdict(float)
            self.samples = defaultdict(lambda: deque(maxlen=512))
            self.waits = defaultdict(float)
            self.actions = defaultdict(lambda: dict(success=0, failure=0, elapsed_s=0.))
            self.jitters = deque(maxlen=512)
            self.cycles = []
            self.cycle_started = self.started
            self.trade_started = None
            self.state = 'measuring'

    def record_stage(self, name, start, end, category='fixed', requested=None):
        with self.lock:
            if self.state != 'measuring':
                return
            overlap = max(0., min(end, self.deadline)-max(start, self.started))
            if overlap <= 0:
                return
            self.totals[name] += overlap
            if name == 'wait':
                self.waits[category] += overlap
            if start >= self.started and end <= self.deadline:
                elapsed = end-start
                self.counts[name] += 1
                self.sums[name] += elapsed
                self.samples[name].append(elapsed)
                if name == 'wait' and requested is not None and elapsed >= requested:
                    self.jitters.append(elapsed-requested)

    def record_action(self, name, start, end, success):
        with self.lock:
            if self.state == 'measuring' and self.started <= start < self.deadline and end > start and (end <= self.deadline or not success):
                row = self.actions[name]
                row['success' if success else 'failure'] += 1
                row['elapsed_s'] += end-start

    def begin_trade(self):
        with self.lock:
            if self.state == 'measuring':
                self.trade_started = self.clock()

    def cycle_completed(self, coins):
        with self.lock:
            if self.state != 'measuring':
                return
            now = self.clock()
            if now <= self.deadline:
                self.cycles.append(dict(total_s=now-self.cycle_started,
                    operation_s=now-self.trade_started if self.trade_started is not None else None, coins=coins))
            self.cycle_started = now
            self.trade_started = None

    def progress(self):
        with self.lock:
            if self.state != 'measuring':
                return self.state, 0.
            return self.state, min(60., max(0., self.clock()-self.started))

    def finish_if_due(self):
        with self.lock:
            if self.state != 'measuring' or self.clock() < self.deadline:
                return None
            self.state = 'complete'
            result = self._report(60., True)
            self.last_result = result
            return result

    def interrupt(self):
        with self.lock:
            if self.state != 'measuring':
                return None
            elapsed = min(60., max(0., self.clock()-self.started))
            # If Stop arrives after the measurement window, it is still a full
            # minute; completion is delivered after the current input is released.
            complete = elapsed >= 60.
            self.state = 'complete' if complete else 'interrupted'
            report = self._report(elapsed, complete)
            if complete:
                self.last_result = report
            return report

    def _report(self, elapsed, complete):
        stages = {}
        for name, total in self.totals.items():
            values = sorted(self.samples[name])
            count = self.counts[name]
            stages[name] = dict(count=count, total_ms=round(total*1000, 3),
                mean_ms=round(self.sums[name]*1000/count, 3) if count else None,
                p95_ms=round(values[math.ceil(len(values)*.95)-1]*1000, 3) if values else None)
        def mean(name, fallback=0.):
            return (stages.get(name, {}).get('mean_ms') or fallback*1000)/1000
        def successes(name):
            return self.actions[name]['success']
        old = self.settings
        recommended = old.dump()
        reasons = []
        coverage = dict(refresh=successes('refresh_ready') >= 3,
                        drag=successes('drag') >= 2,
                        action=successes('sale') >= 2 and successes('key') >= 4)
        enough_scan = self.counts['capture'] >= 10 and self.counts['name_match'] >= 10
        jitter = sum(self.jitters)/len(self.jitters) if self.jitters else 0.
        frame = mean('capture')+mean('name_match')*self.target_count+mean('free_match')
        if complete and enough_scan:
            if coverage['refresh']:
                recommended['refresh_delay'] = min(10., max(.01, _up((frame+jitter)*1.10)))
            else:
                reasons.append('刷新成功样本不足3次：刷新等待沿用当前值')
            if coverage['drag']:
                base = max(.04, mean('capture')+mean('coin_match')+jitter, mean('input_send')*4)
                recommended['drag_duration'] = min(5., _up(base*1.10))
            else:
                reasons.append('成功拖拽不足2次：拖拽时长沿用当前值')
            if coverage['action']:
                hold = max(min(.025, old.action_wait_multiplier*.05), frame*.30+jitter,
                           (stages.get('input_send', {}).get('p95_ms') or mean('input_send')*1000)*.002)
                recommended['action_wait_multiplier'] = min(3., max(.01, _up(hold*1.10/.05)))
            else:
                reasons.append('成功卖出不足2次：动作等待倍率沿用当前值')
        else:
            reasons.append('未满60秒或截图/姓名检索样本不足：不生成速度建议')
        failures = sum(row['failure'] for row in self.actions.values())
        if failures:
            for key in recommended:
                recommended[key] = max(recommended[key], old.dump()[key])
            reasons.append('窗口内有未确认动作：建议不低于当前参数')
        candidate = TimingSettings(**recommended).dump() if complete and enough_scan else None
        # Split waits first, so drag/refresh waits are not counted twice when
        # projecting a different setting. The projection assumes no extra retries.
        projected = None
        average = sum(c['total_s'] for c in self.cycles)/len(self.cycles) if self.cycles else None
        operations = [c['operation_s'] for c in self.cycles if c['operation_s'] is not None]
        if candidate and average:
            spent_wait = self.totals['wait']
            proposed_window = elapsed-spent_wait+self.waits['fixed']
            proposed_window += self.waits['scaled']*candidate['action_wait_multiplier']/old.action_wait_multiplier
            proposed_window += self.waits['refresh']*candidate['refresh_delay']/old.refresh_delay
            proposed_window += self.waits['drag']*candidate['drag_duration']/old.drag_duration
            projected = max(.01, average*max(.01, proposed_window)/elapsed)
        return dict(schema=1, device_id=self.identity, complete=complete, measured_seconds=round(elapsed, 3),
            delivery_seconds=round(self.clock()-self.started, 3), completed_cycles=len(self.cycles),
            coin_icons=sum(c['coins'] for c in self.cycles), mean_round_seconds=round(average, 3) if average else None,
            mean_operation_seconds=round(sum(operations)/len(operations), 3) if operations else None,
            projected_round_seconds=round(projected, 3) if projected else None,
            projected_rounds_per_minute=round(60/projected, 2) if projected else None,
            stages=stages, waits_seconds={k: round(v, 4) for k, v in self.waits.items()},
            current=old.dump(), candidate=candidate, coverage=coverage, actions=dict(self.actions),
            target_count=self.target_count, margin=.10, game_limit_calibrated=False,
            notes=reasons+['理论耗时假设动作一次成功；建议为本机估算，可手动修改，不自动应用'])

    def load(self, path):
        try:
            result = json.loads(Path(path).read_text(encoding='utf-8'))
            if not isinstance(result, dict) or result.get('schema') != 1 or result.get('device_id') != self.identity:
                return False
            if result.get('complete') is not True or result.get('measured_seconds') != 60.:
                return False
            if type(result.get('completed_cycles')) is not int or result['completed_cycles'] < 0:
                return False
            for key in ('mean_round_seconds', 'mean_operation_seconds', 'projected_round_seconds'):
                value = result.get(key)
                if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value <= 0):
                    return False
            candidate = result.get('candidate')
            if candidate is not None:
                if not isinstance(candidate, dict):
                    return False
                TimingSettings(**candidate)
            self.last_result = result
            return True
        except (OSError, ValueError, TypeError):
            return False


def measured_action(name):
    def decorate(function):
        @wraps(function)
        def run(helper, *args, **kwargs):
            session = getattr(helper, 'minute_calibration', None)
            start = perf_counter() if session is not None else None
            previous = getattr(helper, '_wait_tag', 'fixed')
            if name == 'drag':
                helper._wait_tag = 'drag'
            success = False
            result = None
            try:
                result = function(helper, *args, **kwargs)
                success = bool(result)
                return result
            finally:
                helper._wait_tag = previous
                if session is not None:
                    end = perf_counter()
                    if not (name == 'refresh_ready' and result == 'rescan'):
                        session.record_action(name, start, end, success)
                    if name == 'refresh_ready' and getattr(helper, 'refresh_attempts', 1)>1:
                        session.record_action('refresh_retry', start, end, False)
        return run
    return decorate
