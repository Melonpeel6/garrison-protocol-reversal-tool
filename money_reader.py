"""Read only the configured currency crop, using bundled offline OCR models."""
import re
import threading

import cv2
import numpy as np
from performance_stats import PERFORMANCE

DEFAULT_MONEY_REGION = (1540, 733, 1607, 775)


class MoneyReader:
    def __init__(self):
        self.engine = None
        self.lock = threading.Lock()

    def _engine(self):
        if self.engine is None:
            from pathlib import Path
            import rapidocr
            from rapidocr import RapidOCR
            model = Path(rapidocr.__file__).parent/'models'/'PP-OCRv6_rec_small.onnx'
            if not model.exists():
                raise RuntimeError('缺少内置数字识别模型，请使用完整发行包。')
            self.engine = RapidOCR(params={
                'Global.use_det': False, 'Global.use_cls': False, 'Global.use_rec': True,
                'Global.log_level': 'error',
                'EngineConfig.onnxruntime.intra_op_num_threads': 1,
                'EngineConfig.onnxruntime.inter_op_num_threads': 1,
                'Rec.model_path': str(model),
            })
        return self.engine

    @PERFORMANCE.measure('balance_ocr')
    def read(self, image, region=DEFAULT_MONEY_REGION):
        x1, y1, x2, y2 = region
        crop = np.asarray(image.crop(region).convert('RGB'))
        if crop.size == 0:
            return None, 0.0
        hsv = cv2.cvtColor(crop, cv2.COLOR_RGB2HSV)
        yellow = cv2.inRange(hsv, (10, 70, 140), (50, 255, 255))
        if cv2.countNonZero(yellow) < 12:
            return None, 0.0
        with self.lock:
            engine = self._engine()
            bgr = cv2.cvtColor(crop, cv2.COLOR_RGB2BGR)
            bgr = cv2.resize(bgr, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
            bgr = cv2.copyMakeBorder(bgr, 12, 12, 12, 12, cv2.BORDER_CONSTANT, value=(20, 20, 20))
            output = engine(bgr, use_det=False, use_cls=False, use_rec=True)
            texts, scores = getattr(output, 'txts', None), getattr(output, 'scores', None)
            if not texts or scores is None:
                return None, 0.0
            candidates = []
            for text, score in zip(texts, scores):
                value = str(text).strip().replace(',', '').replace('，', '').replace(' ', '')
                if re.fullmatch(r'\d{1,7}', value) and float(score) >= 0.85:
                    candidates.append((int(value), float(score)))
            return max(candidates, key=lambda item: item[1]) if candidates else (None, 0.0)
