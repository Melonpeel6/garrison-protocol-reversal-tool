"""Hysteresis for optional operator purchases; no UI or game input dependencies."""
from dataclasses import dataclass
import math

LOW_BALANCE = 20
RESUME_BALANCE = 40
BALANCE_CONFIDENCE = .90


@dataclass
class PurchasePolicy:
    restricted: bool = False
    valid: bool = False
    balance: int | None = None
    low_balance: int = LOW_BALANCE
    resume_balance: int = RESUME_BALANCE
    enabled: bool = True
    recovery_target_key: str | None = None
    recovery_target_name: str = ''

    def is_recovery_target(self, target):
        if self.recovery_target_key is None:
            return getattr(target, 'replenishes_funds', getattr(target, 'is_wuyou', False))
        return bool(self.recovery_target_key and getattr(target, 'key', None) == self.recovery_target_key)

    def __post_init__(self):
        self.validate_limits(self.low_balance, self.resume_balance)

    @staticmethod
    def validate_limits(lower, upper):
        if type(lower) is not int or type(upper) is not int or not 0 <= lower < upper <= 99:
            raise ValueError('资金阈值需为整数，满足 0≤触发下限<恢复上限≤99。')

    def set_thresholds(self, lower, upper):
        self.validate_limits(lower, upper)
        self.low_balance, self.resume_balance = lower, upper
        if self.valid:
            self.observe(self.balance, 1.)

    def observe(self, value, confidence=0.):
        try:
            reliable = type(value) is int and value >= 0 and math.isfinite(confidence) and confidence >= BALANCE_CONFIDENCE
        except TypeError:
            reliable = False
        self.valid = reliable
        if not reliable:
            return
        self.balance = value
        if value < self.low_balance:
            self.restricted = True
        elif value >= self.resume_balance:
            self.restricted = False

    def allows(self, target):
        return not self.enabled or self.is_recovery_target(target) or (self.valid and not self.restricted)

    @property
    def mode(self):
        if not self.enabled:
            return 'disabled'
        return 'unknown' if not self.valid else 'restricted' if self.restricted else 'normal'

    @property
    def caption(self):
        if not self.enabled:
            return '余额OCR已关闭：资金保护暂停\n按已启用目标购买；遮挡金币需开启OCR验证。'
        target = self.recovery_target_name or ('乌有、诗怀雅' if self.recovery_target_key is None else '')
        restriction = f'仅购买已启用的 {target}' if target else '未选补金币目标，暂停购买'
        first = {'unknown': '余额未确认：'+restriction,
                 'restricted': '资金保护中：'+restriction,
                 'normal': '正常购买已启用目标'}[self.mode]
        return first+f'\n低于{self.low_balance}限制其他购买，达到{self.resume_balance}恢复。'
