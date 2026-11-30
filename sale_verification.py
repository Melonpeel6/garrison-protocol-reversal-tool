"""Track features introduced by a purchase instead of requiring identical ground."""
from dataclasses import dataclass
import math

import numpy as np
from performance_stats import PERFORMANCE


@dataclass
class UnitEvidence:
    region: tuple
    before: object
    bought: object
    mask: object


class UnitSignature:
    def __init__(self, patches):
        self.patches = patches

    @classmethod
    @PERFORMANCE.measure('sale_check')
    def build(cls, before, bought, point):
        x, y = map(round, point)
        # Include the body and level marker above the clicked feet. The old
        # 56x50 box mostly covered the shadow, spawn ring and mouse pointer.
        left, top = max(0, x-90), max(0, y-155)
        right, bottom = min(before.width, x+50), min(before.height, y+25)
        a = np.asarray(before.crop((left, top, right, bottom)).convert('RGB'), dtype=np.float32)
        b = np.asarray(bought.crop((left, top, right, bottom)).convert('RGB'), dtype=np.float32)
        change = np.abs(b-a).mean(axis=2)
        size = 20
        candidates = []
        for py in range(0, change.shape[0]-size+1, 10):
            for px in range(0, change.shape[1]-size+1, 10):
                patch = change[py:py+size, px:px+size]
                mask = patch >= 18
                if np.count_nonzero(mask) >= 100:
                    candidates.append((float(patch.mean()), px, py, mask.copy()))
        if not candidates or max(c[0] for c in candidates) < 12:
            return cls([])
        minimum = max(12., max(c[0] for c in candidates)*.55)
        patches = []
        for score, px, py, mask in sorted(candidates, key=lambda row: row[0], reverse=True):
            if score < minimum:
                break
            region = (left+px, top+py, left+px+size, top+py+size)
            if any(max(0, min(region[2], p.region[2])-max(region[0], p.region[0])) *
                   max(0, min(region[3], p.region[3])-max(region[1], p.region[1])) > 40 for p in patches):
                continue
            patches.append(UnitEvidence(region, a[py:py+size, px:px+size].copy(),
                                        b[py:py+size, px:px+size].copy(), mask))
            if len(patches) == 3:
                break
        return cls(patches)

    @PERFORMANCE.measure('sale_check')
    def evaluate(self, image):
        gone = present = 0
        details = []
        for patch in self.patches:
            current = np.asarray(image.crop(patch.region).convert('RGB'), dtype=np.float32)
            baseline_distance = np.abs(current-patch.before).mean(axis=2)[patch.mask]
            bought_distance = np.abs(current-patch.bought).mean(axis=2)[patch.mask]
            restored = float(np.mean(baseline_distance < bought_distance*.75))
            retained = float(np.mean(bought_distance < baseline_distance*.75))
            gone += restored >= .65 and retained <= .25
            present += retained >= .65 and restored <= .25
            details.append(dict(region=patch.region, restored=round(restored, 4), retained=round(retained, 4)))
        required = max(2, math.ceil(len(self.patches)*2/3))
        return dict(gone=gone >= required, present=present >= required,
                    gone_votes=int(gone), present_votes=int(present), patches=len(self.patches), details=details)
