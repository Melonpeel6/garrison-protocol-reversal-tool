"""Bounded temporal confirmation of shop names, independent of input pacing."""
from collections import deque
from dataclasses import dataclass
from time import monotonic

import numpy as np

TEXT_MOTION_REGION = (175, 925, 1430, 962)


def name_motion(before, after):
    # Keep the animated blue rarity border and portrait effects out of the
    # empty-shop decision. Name matching still uses the full configured region.
    a = np.asarray(before.crop(TEXT_MOTION_REGION).convert('L'), dtype=np.int16)
    b = np.asarray(after.crop(TEXT_MOTION_REGION).convert('L'), dtype=np.int16)
    return float(np.mean(np.abs(a-b)))


@dataclass
class ShopDecision:
    state: str
    image: object
    target: object = None
    score: float = -1.
    point: object = None
    samples: int = 0
    trace: object = None


def scan_shop(image, scan, capture, wait, running, threshold, interval=.06, max_frames=16, timeout=1.2):
    """Require two strict hits in three frames; only refresh after three settled misses.

    Near matches reserve the shop for more observation but never authorize a buy.
    A single fading/shifted frame can neither trigger a purchase nor skip a target.
    """
    history = deque(maxlen=2)
    trace = []
    previous = None
    empty_streak = 0
    below_streak = 0
    started = monotonic()
    cycle_started = started
    hint = max(.80, threshold-.07)
    for index in range(max_frames):
        if not running():
            return ShopDecision('stopped', image, samples=index, trace=trace)
        target, score, point = scan(image, threshold)
        trace.append(dict(name=target.name if target else None, score=float(score), point=point))
        strict = target is not None and score >= threshold and point is not None
        if strict:
            for old_target, old_point in history:
                if old_target is not None and old_target.key == target.key and max(abs(a-b) for a, b in zip(old_point, point)) <= 8:
                    return ShopDecision('target', image, target, score, point, index+1, trace)
        history.append((target, point) if strict else (None, None))
        motion = name_motion(previous, image) if previous is not None and not strict else None
        if score < threshold:
            below_streak = below_streak+1 if motion is not None and motion <= 3. else 1
        else:
            below_streak = 0
        if score < hint:
            empty_streak = empty_streak+1 if motion is not None and motion <= 3. else 1
            if empty_streak >= 3:
                return ShopDecision('empty', image, samples=index+1, trace=trace)
        else:
            empty_streak = 0
        if index+1 >= max_frames or monotonic()-started >= timeout:
            # A consistently weak resemblance is not a confirmed operator. Give
            # it the whole observation window, then continue instead of stalling
            # on ordinary names that happen to resemble the template.
            if below_streak >= 3 and len(trace) >= 6:
                return ShopDecision('empty', image, samples=len(trace), trace=trace)
            break
        previous = image
        # Screenshot/scan time counts towards sampling cadence instead of
        # unconditionally adding another full interval after expensive captures.
        if not wait(max(0., interval-(monotonic()-cycle_started))):
            return ShopDecision('stopped', image, samples=index+1, trace=trace)
        cycle_started = monotonic()
        image = capture()
    return ShopDecision('uncertain', image, samples=len(trace), trace=trace)
