"""Local ADB screenshot and touch input for a single emulator instance."""
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import re
import shutil
import subprocess

from PIL import Image

from performance_stats import PERFORMANCE


def local_serial(value):
    match = re.fullmatch(r'(?:127\.0\.0\.1:|localhost:|emulator-)([0-9]{1,5})', value)
    return bool(match and 0 < int(match[1]) <= 65535)


def select_serial(output, requested=''):
    rows = [line.split() for line in output.splitlines()]
    devices = {parts[0]: parts[1] for parts in rows if len(parts) >= 2 and local_serial(parts[0])}
    if requested:
        if devices.get(requested) != 'device':
            raise RuntimeError(f'模拟器 {requested} 未就绪（{devices.get(requested, "未连接")}）。请检查ADB开关。')
        return requested
    ready = [serial for serial, state in devices.items() if state == 'device']
    if len(ready) != 1:
        raise RuntimeError('未找到唯一可用的本机模拟器。请填写模拟器的127.0.0.1端口或设备序列号。')
    return ready[0]


@dataclass(frozen=True)
class EmulatorSettings:
    enabled: bool = False
    adb_path: str = ''
    serial: str = ''
    title: str = ''
    refresh_point: tuple | None = None
    sell_key: str = ''
    buy_taps: int = 2

    @classmethod
    def load(cls, data, size):
        if not isinstance(data, dict):
            return cls()
        point = data.get('refresh_point')
        if not (isinstance(point, (list, tuple)) and len(point) == 2 and
                all(type(v) is int and 0 <= v < bound for v, bound in zip(point, size))):
            point = None
        def saved_text(key):
            value = data.get(key)
            return value.strip() if isinstance(value, str) else ''
        key = saved_text('sell_key').upper()
        return cls(data.get('enabled') is True, saved_text('adb_path'), saved_text('serial'), saved_text('title'),
                   tuple(point) if point else None, key if re.fullmatch(r'[A-Z0-9]', key) else '',
                   1 if type(data.get('buy_taps')) is int and data['buy_taps'] == 1 else 2)

    def validate(self):
        if self.serial and not local_serial(self.serial):
            raise ValueError('ADB地址须为本机 127.0.0.1:端口、localhost:端口或 emulator-端口。')
        if self.sell_key and not re.fullmatch(r'[A-Z0-9]', self.sell_key):
            raise ValueError('售出快捷键请填写模拟器键位里的一个英文字母或数字。')
        if self.enabled and not self.title:
            raise ValueError('请填写模拟器窗口标题，或使用“绑定前台窗口”。')
        if self.adb_path and not Path(self.adb_path).expanduser().is_file():
            raise ValueError('找不到指定的 adb.exe，请从模拟器安装目录选择。')


class AdbEmulator:
    def __init__(self, settings, window, recognition_size, runner=subprocess.run):
        self.settings = settings
        self.window = window
        self.recognition_size = recognition_size
        self.runner = runner
        self.raw_size = None
        self.serial = ''
        settings.validate()
        self.executable = str(Path(settings.adb_path).expanduser()) if settings.adb_path else shutil.which('adb')
        if not self.executable:
            raise RuntimeError('找不到 adb.exe，请在“模拟器连接”中选择模拟器自带的 adb.exe。')

    def _command(self, *args, timeout=5., device=True):
        command = [self.executable]
        if device:
            if not self.serial:
                raise RuntimeError('请先连接模拟器。')
            command.extend(('-s', self.serial))
        command.extend(args)
        try:
            result = self.runner(command, capture_output=True, check=False, timeout=timeout,
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError('模拟器ADB命令未完成，请检查连接。') from error
        if result.returncode:
            detail = result.stderr.decode('utf-8', errors='replace').strip()[:200]
            raise RuntimeError('模拟器ADB执行失败'+(f'（{detail}）' if detail else '。'))
        return result.stdout

    def connect(self):
        devices = self._command('devices', device=False).decode('utf-8', errors='replace')
        requested = self.settings.serial
        try:
            self.serial = select_serial(devices, requested)
        except RuntimeError:
            if ':' not in requested:
                raise
            self._command('connect', requested, device=False)
            devices = self._command('devices', device=False).decode('utf-8', errors='replace')
            self.serial = select_serial(devices, requested)

    def capture(self):
        raw = self._command('exec-out', 'screencap', '-p')
        try:
            with Image.open(BytesIO(raw)) as image:
                if image.format != 'PNG':
                    raise ValueError
                width, height = image.size
                rw, rh = self.recognition_size
                if width < 600 or height < 400 or abs(width/height-rw/rh) > .12:
                    raise RuntimeError('模拟器画面比例不匹配。请设为横屏16:9（例如1280×720）。')
                if self.raw_size is not None and self.raw_size != image.size:
                    raise RuntimeError('模拟器分辨率已变化，请重新启动任务并检查点位。')
                self.raw_size = image.size
                return image.convert('RGB').resize(self.recognition_size)
        except (OSError, ValueError, Image.DecompressionBombError) as error:
            raise RuntimeError('ADB未返回有效截图，请确认模拟器已启动并允许ADB。') from error

    def _coordinates(self, point):
        if self.raw_size is None:
            raise RuntimeError('模拟器尚未取得截图，请先测试连接。')
        if not all(0 <= pos < limit for pos, limit in zip(point, self.recognition_size)):
            raise RuntimeError('操作点位超出模拟器画面。')
        return tuple(str(min(raw-1, round(pos*raw/limit)))
                     for pos, raw, limit in zip(point, self.raw_size, self.recognition_size))

    @PERFORMANCE.measure('input_send')
    def tap(self, point):
        self._command('shell', 'input', 'tap', *self._coordinates(point))

    @PERFORMANCE.measure('input_send')
    def swipe(self, start, end, seconds):
        self._command('shell', 'input', 'swipe', *self._coordinates(start), *self._coordinates(end),
                      str(round(seconds*1000)), timeout=seconds+3.)
