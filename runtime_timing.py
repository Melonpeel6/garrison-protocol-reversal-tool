"""Validated user timing controls; defaults retain the original pacing."""
from dataclasses import dataclass, asdict
import math


@dataclass(frozen=True)
class TimingSettings:
    refresh_delay: float = .85
    drag_duration: float = .65
    action_wait_multiplier: float = 1.

    def __post_init__(self):
        self.validate(self.refresh_delay, .01, 10., '刷新等待')
        self.validate(self.drag_duration, .01, 5., '拖拽时长')
        self.validate(self.action_wait_multiplier, .01, 3., '动作等待倍率')

    @staticmethod
    def validate(value, minimum, maximum, label):
        if type(value) not in (int, float) or not math.isfinite(value) or not minimum <= value <= maximum:
            raise ValueError(f'{label}需为{minimum:g}～{maximum:g}之间的数值。')

    @classmethod
    def load(cls, data):
        result = {}
        for name, default, upper, label in [('refresh_delay', .85, 10., '刷新等待'),
                ('drag_duration', .65, 5., '拖拽时长'), ('action_wait_multiplier', 1., 3., '动作等待倍率')]:
            value = data.get(name, default)
            try:
                cls.validate(value, .01, upper, label)
            except ValueError:
                value = default
            result[name] = float(value)
        return cls(**result)

    def dump(self):
        return asdict(self)

    def action_delay(self, seconds):
        return seconds*self.action_wait_multiplier


def recommend_timing(report=None, target_count=1):
    """10% margin on a measured scan budget and explicit empirical input bases.

    Scan latency does not measure the game's minimum animation/response time.
    These values are a fast starting preset, not an auto-calibrated limit.
    """
    stages = (report or {}).get('stages', {})
    if not isinstance(stages, dict):
        stages = {}
    def mean(name, fallback):
        row = stages.get(name, {})
        value = row.get('mean_ms', fallback) if isinstance(row, dict) else fallback
        return value if type(value) in (int, float) and math.isfinite(value) and value > 0 else fallback
    budget_ms = mean('capture', 70.) + mean('name_match', 2.5)*max(1, target_count) + mean('free_match', 1.)
    refresh = min(10., max(.10, math.ceil(budget_ms*1.10/50)*.05))
    return TimingSettings(round(refresh, 2), .11, .55)
