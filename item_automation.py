"""Inventory-first item handling; all input delegates to the existing guarded controller."""
from dataclasses import dataclass, field
import math
import time

from inventory_vision import locate_icon

SIZE = (1680, 1004)
DEFAULT_REGION = (210, 500, 1230, 625)
SHOP_REGION = (165, 900, 1438, 1004)


@dataclass
class InventorySettings:
    enabled: bool = False
    region: tuple = DEFAULT_REGION
    slots: list = field(default_factory=list)
    destroy_mode: str = 'key'
    discard_point: tuple | None = None

    @classmethod
    def load(cls, data):
        result = cls()
        if not isinstance(data, dict):
            return result
        result.enabled = bool(data.get('enabled', False))
        region = data.get('region', DEFAULT_REGION)
        if isinstance(region, (list, tuple)) and len(region) == 4 and all(type(v) is int for v in region) and 0 <= region[0] < region[2] <= SIZE[0] and 0 <= region[1] < region[3] <= SIZE[1]:
            result.region = tuple(region)
        def point(value):
            return isinstance(value, (list, tuple)) and len(value) == 2 and all(type(v) is int for v in value) and 0 <= value[0] < SIZE[0] and 0 <= value[1] < SIZE[1]
        result.slots = [tuple(p) for p in data.get('slots', []) if point(p) and result.region[0] <= p[0] < result.region[2] and result.region[1] <= p[1] < result.region[3]][:24] if isinstance(data.get('slots', []), list) else []
        if data.get('destroy_mode') in ('key', 'drag'):
            result.destroy_mode = data['destroy_mode']
        destination = data.get('discard_point')
        if point(destination) and destination[0] >= 1250 and destination[1] >= 700:
            result.discard_point = tuple(destination)
        return result

    def dump(self):
        return {'enabled': self.enabled, 'region': self.region, 'slots': self.slots,
                'destroy_mode': self.destroy_mode, 'discard_point': self.discard_point}


class ItemAutomation:
    def __init__(self, helper, library, settings, capture, match, change):
        self.h, self.library, self.settings = helper, library, settings
        self.capture, self.match, self.change = capture, match, change
        self.observed = {}
        self.last_used = set()

    def validate(self):
        if not self.settings.enabled:
            return
        if self.library.load_error:
            raise ValueError(self.library.load_error)
        for target in self.library.enabled():
            if target.kind == 'consumable' and not getattr(self.h, 'coin_target_confirmed', False):
                raise ValueError('请先设置金币/消耗品要拖入的目标干员位置。')
            if target.icon_template is None:
                raise ValueError(f'请先框选{target.name}在道具栏中的图标。')
            if target.kind == 'consumable' and target.buy_enabled and target.shop_template is None:
                raise ValueError(f'请先框选{target.name}的商店名称，或关闭该道具的购买。')
            if target.kind == 'equipment' and self.settings.destroy_mode == 'drag' and self.settings.discard_point is None:
                raise ValueError('请先设置右下角销毁位置，或改为选中后按 X。')
            emulator = getattr(self.h, 'emulator', None)
            if target.kind == 'equipment' and emulator and emulator.enabled and self.settings.destroy_mode != 'drag':
                raise ValueError('模拟器清理装备请使用“拖到右下角”，并先标记销毁点。')

    def wait_action(self, seconds):
        return getattr(self.h, 'wait_action', self.h.wait)(seconds)

    def _slots(self, key):
        now = time.monotonic()
        remembered = [p for k, (p, stamp) in self.observed.items() if k[0] == key and now-stamp < 30]
        return list(self.settings.slots)+remembered

    def detect(self, image, target, region=None):
        hit = locate_icon(image, target.icon_template, region or self.settings.region, self._slots(target.key))
        if hit.score >= .90 and hit.center is not None and not hit.partial:
            key = (target.key, round(hit.center[0]/16), round(hit.center[1]/16))
            self.observed[key] = hit.center, time.monotonic()
        return hit

    def find_inventory(self, image):
        found = []
        for target in self.library.enabled():
            if target.icon_template is None:
                continue
            hit = self.detect(image, target)
            if hit.score >= .90 and hit.center is not None:
                found.append((target, hit))
        for i, (a, ah) in enumerate(found):
            for b, bh in found[i+1:]:
                if a.kind != b.kind and math.dist(ah.center, bh.center) < 18 and abs(ah.score-bh.score) < .04:
                    raise RuntimeError('同一道具同时匹配到消耗品和装备规则，已暂停。请重新框选区分图标。')
        resolved = []
        for pair in sorted(found, key=lambda item: item[1].score, reverse=True):
            if not any(math.dist(pair[1].center, previous[1].center) < 18 for previous in resolved):
                resolved.append(pair)
        return min(resolved, key=lambda pair: (pair[0].kind != 'equipment', pair[1].center[0])) if resolved else None

    def process_inventory(self, handle):
        self.last_used = set()
        if not self.settings.enabled or not self.library.enabled():
            return 0, 0
        active = {t.key for t in self.library.enabled()}
        x1, y1, x2, y2 = self.settings.region
        self.observed = {key: value for key, value in self.observed.items() if key[0] in active
                         and time.monotonic()-value[1] < 30
                         and x1 <= value[0][0] < x2 and y1 <= value[0][1] < y2}
        used = destroyed = 0
        for operation in range(20):
            candidate = None
            for frame in range(5):
                if not self.h.running.is_set() or (frame and not self.wait_action(.12)):
                    return None
                before = self.capture(handle)
                candidate = self.find_inventory(before)
                if candidate:
                    break
            if not candidate:
                if any(time.monotonic()-stamp < 30 for _, stamp in self.observed.values()):
                    raise RuntimeError('刚才识别到的道具被完全遮挡，无法确认身份，已暂停。请调整站位或重新框选图标。')
                return used, destroyed
            target, hit = candidate
            self.h.current_target_name = target.name
            cx, cy = hit.center
            th, tw = target.icon_template.shape
            x1, y1, x2, y2 = self.settings.region
            local = (max(x1, round(cx-tw/2-12)), max(y1, round(cy-th/2-12)),
                     min(x2, round(cx+tw/2+12)), min(y2, round(cy+th/2+12)))
            for _ in range(5):
                if not self.wait_action(.12):
                    return None
                confirm = self.capture(handle)
                stable = self.detect(confirm, target, local)
                if stable.score >= .90 and stable.center is not None and math.dist(hit.center, stable.center) <= 12:
                    break
            else:
                self.h.save_coin_diagnostics(before, confirm, failed=True)
                raise RuntimeError(f'{target.name}图标持续变化或被遮挡，已暂停，未操作。')
            if target.kind == 'consumable':
                self.h.current_phase = 'item_use'
                success = self.h.drag(handle, stable.grab, self.h.coin_target)
            else:
                self.h.current_phase = 'item_destroy'
                if self.settings.destroy_mode == 'key' and not stable.partial:
                    success = self.h.click(handle, stable.grab) and self.wait_action(.20) and self.h.press_key(handle, 0x58, '道具销毁 X')
                else:
                    if self.settings.discard_point is None:
                        raise RuntimeError('装备被遮挡，已禁止按 X，以免误卖干员。请设置拖拽销毁点或调整站位。')
                    success = self.h.drag(handle, stable.grab, self.settings.discard_point)
            if not success or not self.wait_action(.60):
                return None
            absent = present = 0
            for frame in range(8):
                if frame and not self.wait_action(.14):
                    return None
                after = self.capture(handle)
                remaining = self.detect(after, target, local)
                if remaining.score >= .82:
                    present += 1
                    absent = 0
                else:
                    absent += 1
                if absent >= 5 or present >= 2:
                    break
            if absent < 5:
                self.h.save_coin_diagnostics(before, after, failed=True)
                raise RuntimeError(f'{target.name}操作后未确认图标消失，已暂停，未重复操作。')
            self.observed = {k: value for k, value in self.observed.items()
                             if not (k[0] == target.key and math.dist(value[0], hit.center) < 30)}
            self.h.read_balance(after, force=True)
            if target.kind == 'consumable':
                used += 1
                self.last_used.add(target.key)
            else:
                destroyed += 1
            self.h.say(f'{target.name}已'+('使用' if target.kind == 'consumable' else '销毁')+'，图标已连续多帧消失。')
        raise RuntimeError('本轮道具操作达到20次上限，已暂停。')

    def find_purchase(self, image, threshold):
        found = []
        if not self.settings.enabled:
            return None
        for target in self.library.enabled():
            if not target.can_buy or not self.h.get_purchase_policy().allows(target):
                continue
            score, point = self.match(image, target.shop_template, SHOP_REGION)
            if score >= threshold:
                found.append((target, score, point))
        return min(found, key=lambda item: item[2][0]) if found else None

    def buy_and_use(self, handle, candidate, delay, threshold):
        target, score, point = candidate
        if not target.can_buy:
            raise RuntimeError('装备清理规则不能用于商店购买。')
        if not self.wait_action(.18):
            return False
        before = self.capture(handle)
        th, tw = target.shop_template.shape
        local = (max(SHOP_REGION[0], round(point[0]-tw/2-8)), max(SHOP_REGION[1], round(point[1]-th/2-8)),
                 min(SHOP_REGION[2], round(point[0]+tw/2+8)), min(SHOP_REGION[3], round(point[1]+th/2+8)))
        again, confirmed = self.match(before, target.shop_template, local)
        if again < threshold or math.dist(point, confirmed) > 8:
            raise RuntimeError(f'{target.name}商店卡片未稳定，未购买。')
        amount = self.h.read_balance(before, force=True)
        if amount is None or not self.h.get_purchase_policy().allows(target):
            self.h.say(f'资金保护：暂不购买消耗品{target.name}。')
            return 'skipped'
        self.h.current_phase = 'item_buy'
        self.h.current_target_name = target.name
        if not self.h.click(handle, (confirmed[0], confirmed[1]-105), count=2) or not self.wait_action(max(.85, delay)):
            return False
        bought = self.capture(handle)
        region = (round(confirmed[0]-65), round(confirmed[1]-150), round(confirmed[0]+65), round(confirmed[1]+25))
        if self.change(before, bought, region) < 8:
            raise RuntimeError(f'{target.name}购买后卡片未变化，已暂停，未重复购买。')
        result = self.process_inventory(handle)
        if result is None:
            return False
        if target.key not in self.last_used:
            self.h.save_coin_diagnostics(before, bought, failed=True)
            raise RuntimeError(f'已购买{target.name}，但未确认使用。请检查道具栏图标模板、栏位区域或遮挡。')
        return True
