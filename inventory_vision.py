"""Conservative partial matching at configured or previously observed item slots."""
from dataclasses import dataclass
import math

import cv2
import numpy as np


@dataclass
class IconDetection:
    score: float
    center: tuple | None
    grab: tuple | None
    partial: bool = False


def partial_icon(image, template, region, slots, threshold=.94):
    if not isinstance(template, np.ndarray) or template.ndim != 2 or not slots:
        return None
    gray = cv2.cvtColor(np.asarray(image.convert('RGB')), cv2.COLOR_RGB2GRAY)
    x1, y1, x2, y2 = region
    best = None
    for scale in (.9, 1., 1.1):
        pattern = cv2.resize(template, None, fx=scale, fy=scale)
        h, w = pattern.shape
        ph, pw = max(10, round(h*.44)), max(10, round(w*.44))
        if ph >= h or pw >= w:
            continue
        pieces = [(0, 0), (w-pw, 0), (0, h-ph), (w-pw, h-ph)]
        for sx, sy in slots:
            if not (x1 <= sx < x2 and y1 <= sy < y2):
                continue
            votes = []
            for px, py in pieces:
                patch = pattern[py:py+ph, px:px+pw]
                if float(patch.std()) < 15:
                    continue
                left, top = round(sx-w/2+px), round(sy-h/2+py)
                ax, ay = max(x1, left-6), max(y1, top-6)
                bx, by = min(x2, left+pw+6), min(y2, top+ph+6)
                crop = gray[ay:by, ax:bx]
                if crop.shape[0] < ph or crop.shape[1] < pw:
                    continue
                scores = cv2.matchTemplate(crop, patch, cv2.TM_CCOEFF_NORMED)
                _, score, _, point = cv2.minMaxLoc(scores)
                if not np.isfinite(score) or score < threshold:
                    continue
                anchor = (ax+point[0]-px+w/2, ay+point[1]-py+h/2)
                grab = (ax+point[0]+pw/2, ay+point[1]+ph/2)
                votes.append((score, anchor, grab, (px, py)))
            for i, a in enumerate(votes):
                for b in votes[i+1:]:
                    if math.dist(a[1], b[1]) > 4 or math.dist(a[3], b[3]) < min(w, h)*.4:
                        continue
                    score = (a[0]+b[0])/2
                    anchor = ((a[1][0]+b[1][0])/2, (a[1][1]+b[1][1])/2)
                    # Start on a patch that actually matched, not the occluded center.
                    grab = a[2] if a[0] >= b[0] else b[2]
                    if best is None or score > best.score:
                        best = IconDetection(score, anchor, grab, True)
    return best


def locate_icon(image, template, region, slots=(), threshold=.90):
    gray = cv2.cvtColor(np.asarray(image.convert('RGB')), cv2.COLOR_RGB2GRAY)
    x1, y1, x2, y2 = region
    crop = gray[y1:y2, x1:x2]
    best = IconDetection(-1., None, None)
    for scale in (.9, .95, 1., 1.05, 1.1):
        pattern = cv2.resize(template, None, fx=scale, fy=scale)
        h, w = pattern.shape
        if h > crop.shape[0] or w > crop.shape[1]:
            continue
        _, score, _, point = cv2.minMaxLoc(cv2.matchTemplate(crop, pattern, cv2.TM_CCOEFF_NORMED))
        if np.isfinite(score) and score > best.score:
            center = (x1+point[0]+w/2, y1+point[1]+h/2)
            best = IconDetection(float(score), center, center)
    if best.score >= threshold:
        return best
    partial = partial_icon(image, template, region, slots)
    return partial or best
