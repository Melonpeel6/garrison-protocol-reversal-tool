"""Bounded background saves for replaceable success diagnostics."""
import json
import logging
from pathlib import Path
from threading import Condition, Thread
from time import monotonic

logger = logging.getLogger(__name__)


def write_diagnostics(images, metadata=None):
    for path, image in images:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name+'.tmp')
        image.save(temporary, format='PNG', compress_level=1)
        temporary.replace(path)
    if metadata:
        path, data = metadata
        path = Path(path)
        temporary = path.with_name(path.name+'.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(path)


class DiagnosticWriter:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.condition = Condition()
        self.pending = {}
        self.writing = False
        self.thread = None
        self.last_error = None

    def submit_latest(self, kind, images, metadata=None):
        if kind not in ('trade', 'coin'):
            raise ValueError('Unknown diagnostic kind')
        with self.condition:
            # At most two pending groups; newer success frames replace an older
            # pending group of the same kind, without retaining an endless queue.
            self.pending[kind] = (images, metadata)
            if self.thread is None:
                self.thread = Thread(target=self._work, daemon=True, name='diagnostic-images')
                self.thread.start()
            self.condition.notify_all()

    def _work(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: bool(self.pending))
                key = next(iter(self.pending))
                images, metadata = self.pending.pop(key)
                self.writing = True
            try:
                write_diagnostics(images, metadata)
            except Exception as error:
                self.last_error = str(error)
                logger.exception('后台诊断截图保存失败')
            finally:
                with self.condition:
                    self.writing = False
                    self.condition.notify_all()

    def flush(self, timeout=2.):
        deadline = monotonic()+timeout
        with self.condition:
            while self.pending or self.writing:
                remaining = deadline-monotonic()
                if remaining <= 0:
                    return False
                self.condition.wait(remaining)
        return self.last_error is None
