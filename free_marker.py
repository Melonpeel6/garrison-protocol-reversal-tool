"""Recognize the FREE word above the refresh button, independently of operators."""
from functools import lru_cache

import cv2
import numpy as np

from app_paths import resource_path
from performance_stats import PERFORMANCE

FREE_REGION = (1450, 595, 1650, 650)
FREE_CALIBRATION_AREA = (1100, 450, 1680, 825)
FREE_THRESHOLD = .90
FREE_CHECK_FRAMES = 8


@lru_cache(maxsize=1)
def reference_word():
    reference = cv2.imdecode(np.fromfile(resource_path('resources/free_default.png'), dtype=np.uint8), 0)
    if reference is None:
        raise RuntimeError('缺少内置 FREE 文字模板，请使用完整发行包。')
    # Exclude the changing x1/xN counter to the right of FREE.
    return reference[:, :65].copy()


@lru_cache(maxsize=8)
def approved_user_word(shape, pixels):
    """Recover only the FREE word from valid user crops; ignore button-only crops."""
    image = np.frombuffer(pixels, np.uint8).reshape(shape)
    best = (-1.0, None)
    for scale in (.55, .65, .75, .85, .9, .95, 1., 1.05, 1.1, 1.2, 1.3):
        word = cv2.resize(reference_word(), None, fx=scale, fy=scale)
        h, w = word.shape
        if h > image.shape[0] or w > image.shape[1]:
            continue
        scores = cv2.matchTemplate(image, word, cv2.TM_CCOEFF_NORMED)
        _, score, _, point = cv2.minMaxLoc(scores)
        if np.isfinite(score) and score > best[0]:
            x, y = point
            best = score, image[y:y+h, x:x+w].copy()
    return best[1] if best[0] >= .80 else None


@PERFORMANCE.measure('free_match')
def find_free(image, user_template=None, region=FREE_REGION):
    x1, y1, x2, y2 = region
    crop = cv2.cvtColor(np.asarray(image.crop(region).convert('RGB')), cv2.COLOR_RGB2GRAY)
    patterns = [reference_word()]
    if isinstance(user_template, np.ndarray) and user_template.ndim == 2:
        word = approved_user_word(user_template.shape, user_template.astype(np.uint8).tobytes())
        if word is not None:
            patterns.append(word)
    best = (-1.0, None)
    for original in patterns:
        for scale in (.9, .95, 1., 1.05, 1.1):
            pattern = cv2.resize(original, None, fx=scale, fy=scale)
            h, w = pattern.shape
            if h > crop.shape[0] or w > crop.shape[1]:
                continue
            scores = cv2.matchTemplate(crop, pattern, cv2.TM_CCOEFF_NORMED)
            scores = np.nan_to_num(scores, nan=-1., posinf=-1., neginf=-1.)
            _, score, _, point = cv2.minMaxLoc(scores)
            if score > best[0]:
                best = float(score), (x1+point[0]+w/2, y1+point[1]+h/2)
    return best


def valid_free_region(region):
    if not isinstance(region, (tuple, list)) or len(region) != 4 or not all(type(n) is int for n in region):
        return False
    x1, y1, x2, y2 = region
    left, top, right, bottom = FREE_CALIBRATION_AREA
    return left <= x1 < x2 <= right and top <= y1 < y2 <= bottom and 24 <= x2-x1 <= 270 and 12 <= y2-y1 <= 140


def calibrate_free_region(image, selection):
    """Validate the actual FREE word, then keep only a small search area around it."""
    x1, y1, x2, y2 = selection
    left, top, right, bottom = FREE_CALIBRATION_AREA
    selection = (max(left, x1), max(top, y1), min(right, x2), min(bottom, y2))
    if selection[2]-selection[0] < 24 or selection[3]-selection[1] < 12:
        raise ValueError('请在商店右侧框住完整 FREE 字样，可连右侧次数一起框。')
    score, point = find_free(image, region=selection)
    if point is None or score < FREE_THRESHOLD:
        raise ValueError(f'选区未检测到完整 FREE 字样（匹配度 {score:.2f}）。请确认画面确实显示 FREE，并把四个字母都框进去。')
    x, y = map(round, point)
    return (max(left, x-82), max(top, y-35), min(right, x+82), min(bottom, y+35))
