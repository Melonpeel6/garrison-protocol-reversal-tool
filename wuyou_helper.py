"""Windows PC: continuously refresh, buy Wuyou, sell with X and collect coins."""
import ctypes
from ctypes import wintypes
import logging
import json
import sys
import threading
import time
import math
from collections import deque
from dataclasses import asdict, replace
from pathlib import Path
from app_paths import data_dir, resource_path, APP_NAME, APP_VERSION, init_frozen_runtime
init_frozen_runtime()
import tkinter as tk
from tkinter import filedialog, messagebox
from operator_targets import TargetLibrary
from helper_ui import HelperUI
from money_reader import MoneyReader, DEFAULT_MONEY_REGION
from free_marker import (find_free, FREE_REGION, FREE_THRESHOLD, FREE_CHECK_FRAMES,
                         FREE_CALIBRATION_AREA, calibrate_free_region, valid_free_region)
from purchase_policy import PurchasePolicy
from item_targets import ItemLibrary
from item_automation import InventorySettings, ItemAutomation
from inventory_vision import IconDetection, partial_icon
from runtime_timing import TimingSettings, recommend_timing
from shop_recognition import scan_shop
from performance_stats import PERFORMANCE
from sale_verification import UnitSignature
from diagnostic_writer import DiagnosticWriter, write_diagnostics
from minute_calibration import MinuteCalibration, measured_action
from emulator_controller import AdbEmulator, EmulatorSettings

try:
    import cv2
    import numpy as np
    from PIL import Image, ImageGrab, ImageTk
except ImportError:
    tk.Tk().withdraw()
    messagebox.showerror('缺少依赖', '请先运行 start.cmd，或安装 pillow、numpy、opencv-python。')
    raise SystemExit(1)

user32 = ctypes.WinDLL('user32', use_last_error=True)
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    user32.SetProcessDPIAware()
user32.GetForegroundWindow.restype = wintypes.HWND
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                     wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
                                     ctypes.POINTER(ctypes.c_size_t)]
user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [('dx', wintypes.LONG), ('dy', wintypes.LONG),
                ('mouseData', wintypes.DWORD), ('dwFlags', wintypes.DWORD),
                ('time', wintypes.DWORD), ('dwExtraInfo', ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [('wVk', wintypes.WORD), ('wScan', wintypes.WORD),
                ('dwFlags', wintypes.DWORD), ('time', wintypes.DWORD),
                ('dwExtraInfo', ctypes.c_size_t)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [('uMsg', wintypes.DWORD), ('wParamL', wintypes.WORD), ('wParamH', wintypes.WORD)]


class INPUTDATA(ctypes.Union):
    _fields_ = [('mi', MOUSEINPUT), ('ki', KEYBDINPUT), ('hi', HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ('data',)
    _fields_ = [('type', wintypes.DWORD), ('data', INPUTDATA)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
BASE = data_dir()
SIZE = (1680, 1004)  # supplied screenshot, excluding Windows title bar
logger = logging.getLogger('wuyou_helper')
DEFAULT_SELL_POINT = (1275, 605)
DEFAULT_COIN_TARGET = (745, 475)
COIN_REGION = (210, 500, 1230, 625)
COIN_THRESHOLD = 0.86
COIN_SCAN_FRAMES = 5
COIN_CONFIRM_FRAMES = 5
COIN_ABSENT_FRAMES = 5
COIN_RESULT_FRAMES = 12
SHOP_REGION = (165, 900, 1438, 1004)
OPERATOR_CONTEXT_REGION = (SHOP_REGION[0], 875, SHOP_REGION[2], SHOP_REGION[3])
SHOP_NAME_CENTER_Y = 946


def load_settings():
    try:
        settings = json.loads((BASE / 'helper_settings.json').read_text(encoding='utf-8'))
        point = settings.get('sell_point', DEFAULT_SELL_POINT)
        if not (isinstance(point, (list, tuple)) and len(point) == 2 and
                all(isinstance(value, int) for value in point) and
                0 <= point[0] < SIZE[0] and 0 <= point[1] < SIZE[1]):
            raise ValueError('invalid sell point')
        settings['sell_point'] = tuple(point)
        target = settings.get('coin_target', DEFAULT_COIN_TARGET)
        if not (isinstance(target, (list, tuple)) and len(target) == 2 and
                all(isinstance(value, int) for value in target) and
                0 <= target[0] < SIZE[0] and 0 <= target[1] < SIZE[1]):
            target = DEFAULT_COIN_TARGET
        settings['coin_target'] = tuple(target)
        region = settings.get('money_region', DEFAULT_MONEY_REGION)
        if not (isinstance(region, (list, tuple)) and len(region) == 4 and
                all(isinstance(v, int) for v in region) and
                0 <= region[0] < region[2] <= SIZE[0] and 0 <= region[1] < region[3] <= SIZE[1]):
            region = DEFAULT_MONEY_REGION
        settings['money_region'] = tuple(region)
        free_region = settings.get('free_region')
        settings['free_region'] = tuple(free_region) if valid_free_region(free_region) else FREE_REGION
        lower, upper = settings.get('funds_low', 20), settings.get('funds_resume', 40)
        try:
            PurchasePolicy.validate_limits(lower, upper)
        except ValueError:
            lower, upper = 20, 40
        settings['funds_low'], settings['funds_resume'] = lower, upper
        settings.update(TimingSettings.load(settings).dump())
        return settings
    except (OSError, ValueError, TypeError, AttributeError):
        return {'sell_point': DEFAULT_SELL_POINT, 'input_method': 'sendinput', 'auto_sell': True,
                'coin_target': DEFAULT_COIN_TARGET, 'auto_collect': True,
                'money_region': DEFAULT_MONEY_REGION,
                'sell_point_confirmed': False, 'coin_target_confirmed': False}


@PERFORMANCE.measure('input_send')
def send_input(event):
    ctypes.set_last_error(0)
    if user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(INPUT)) != 1:
        error = ctypes.get_last_error()
        raise RuntimeError(f'输入发送失败（Windows错误{error}）。若游戏以管理员运行，助手也需要相同权限。')


def keyboard_event(key, up=False):
    # MaaFramework SeizeInput: virtual key AND mapped scan code, flags 0/KEYUP.
    event = INPUT(type=1)
    event.ki = KEYBDINPUT(wVk=key, wScan=user32.MapVirtualKeyW(key, 0), dwFlags=0x0002 if up else 0)
    send_input(event)


def mouse_event(flags):
    event = INPUT(type=0)
    event.mi = MOUSEINPUT(dwFlags=flags)
    send_input(event)


def absolute_mouse_move(x, y):
    # MAA SeizeInput uses absolute SendInput moves. Include the virtual desktop
    # so negative screen coordinates and secondary monitors work as well.
    left, top, width, height = (user32.GetSystemMetrics(index) for index in (76, 77, 78, 79))
    if width <= 1 or height <= 1:
        raise RuntimeError('无法读取桌面尺寸，未拖拽。')
    if not (left <= x < left + width and top <= y < top + height):
        raise RuntimeError('拖拽坐标超出桌面范围，已停止。')
    event = INPUT(type=0)
    event.mi = MOUSEINPUT(dx=round((x-left)*65535/(width-1)),
                          dy=round((y-top)*65535/(height-1)),
                          dwFlags=0x0001 | 0x8000 | 0x4000)
    send_input(event)


@PERFORMANCE.measure('input_send')
def window_message(handle, message, wparam=0, lparam=0, post=False):
    """MAA-style addressed input; bound synchronous calls so Stop stays usable."""
    ctypes.set_last_error(0)
    if post:
        ok = user32.PostMessageW(handle, message, wparam, lparam)
    else:
        result = ctypes.c_size_t()
        ok = user32.SendMessageTimeoutW(handle, message, wparam, lparam, 0x0002, 200,
                                       ctypes.byref(result))
    if not ok:
        raise RuntimeError(f'窗口消息发送失败（Windows错误{ctypes.get_last_error()}）。'
                           '请检查游戏是否卡住，或游戏与助手的管理员权限是否一致。')


def message_key(handle, key, up=False):
    scan = user32.MapVirtualKeyW(key, 0)
    lparam = 1 | (scan << 16)
    if up:
        lparam |= (1 << 30) | (1 << 31)
    window_message(handle, 0x0101 if up else 0x0100, key, lparam)


@PERFORMANCE.measure('image_check')
def shop_change(before, after):
    # Card artwork only: exclude the animated bottom borders and the battle area.
    region = (175, 770, 1430, 950)
    return float(np.mean(cv2.absdiff(gray(before.crop(region)), gray(after.crop(region)))))


@PERFORMANCE.measure('image_check')
def patch_change(before, after, region):
    return float(np.mean(cv2.absdiff(gray(before.crop(region)), gray(after.crop(region)))))


def game_window():
    handle = user32.FindWindowW(None, '明日方舟')
    if not handle:
        raise RuntimeError('未找到标题为“明日方舟”的游戏窗口。')
    if user32.IsIconic(handle):
        raise RuntimeError('游戏已最小化，请恢复窗口。')
    return handle


def game_is_foreground(handle):
    window = handle.window if isinstance(handle, AdbEmulator) else handle
    return user32.GetForegroundWindow() == window and not user32.IsIconic(window)


def foreground_window_title():
    title = ctypes.create_unicode_buffer(512)
    if not user32.GetWindowTextW(user32.GetForegroundWindow(), title, len(title)):
        return ''
    return title.value


def geometry(handle):
    rect = wintypes.RECT()
    point = wintypes.POINT(0, 0)
    if not user32.GetClientRect(handle, ctypes.byref(rect)):
        raise RuntimeError('无法读取游戏窗口尺寸。')
    if not user32.ClientToScreen(handle, ctypes.byref(point)):
        raise RuntimeError('无法读取游戏窗口位置。')
    w, h = rect.right, rect.bottom
    if w < 600 or h < 400:
        raise RuntimeError('游戏窗口过小。')
    if abs(w / h - SIZE[0] / SIZE[1]) > 0.12:
        raise RuntimeError('游戏宽高比与截图差异过大，请恢复截图中的窗口比例。')
    return point.x, point.y, w, h


@PERFORMANCE.measure('capture')
def capture(handle):
    if not game_is_foreground(handle):
        raise RuntimeError('已暂停：游戏不在前台。切回游戏后按 F8 继续。')
    if isinstance(handle, AdbEmulator):
        return handle.capture()
    x, y, w, h = geometry(handle)
    image = ImageGrab.grab(bbox=(x, y, x + w, y + h), all_screens=True)
    return image.resize(SIZE)


def gray(image):
    return cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2GRAY)


@PERFORMANCE.measure('name_match')
def find(image, template, region):
    x1, y1, x2, y2 = region
    crop = gray(image.crop(region))
    th, tw = template.shape
    if th > crop.shape[0] or tw > crop.shape[1]:
        raise RuntimeError('模板太大，请重新框选文字。')
    score, point = cv2.minMaxLoc(cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED))[1::2]
    return score, (x1 + point[0] + tw / 2, y1 + point[1] + th / 2)


@PERFORMANCE.measure('name_match')
def find_operator_context(image, template, name_anchor_y, threshold):
    """Combine an extended crop with evidence from its aligned name rows."""
    x1, y1, x2, y2 = OPERATOR_CONTEXT_REGION
    crop = gray(image.crop(OPERATOR_CONTEXT_REGION))
    height, width = template.shape
    if height > crop.shape[0] or width > crop.shape[1]:
        raise RuntimeError('模板太大，请重新框选干员姓名。')
    top, bottom = max(0, name_anchor_y-12), min(height, name_anchor_y+12)
    name = template[top:bottom]
    if float(name.std()) < 12:
        return -1., (0., 0.)
    full = cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED)
    rows = full.shape[0]
    names = cv2.matchTemplate(crop[top:rows-1+bottom], name, cv2.TM_CCOEFF_NORMED)
    # A shared trait/role line must not carry an unrelated operator past threshold.
    combined = np.where(names >= max(.78, threshold-.04), .70*names+.30*full, np.minimum(names, full))
    _, score, _, (x, y) = cv2.minMaxLoc(combined)
    return score, (x1+x+width/2, y1+y+name_anchor_y)


@PERFORMANCE.measure('coin_match')
def find_coin(image, template, region=COIN_REGION):
    x1, y1, x2, y2 = region
    crop = gray(image.crop(region))
    best = (-1.0, None)
    for scale in (0.9, 0.95, 1.0, 1.05, 1.1):
        pattern = cv2.resize(template, None, fx=scale, fy=scale)
        th, tw = pattern.shape
        if th > crop.shape[0] or tw > crop.shape[1]:
            continue
        full = cv2.matchTemplate(crop, pattern, cv2.TM_CCOEFF_NORMED)
        # The coin's embossed center is steadier than its sparkling rim/halo.
        mask = np.zeros((th, tw), np.uint8)
        cv2.ellipse(mask, (tw//2, th//2), (round(tw*.39), round(th*.39)),
                    0, 0, 360, 255, -1)
        core = cv2.matchTemplate(crop, pattern, cv2.TM_CCOEFF_NORMED, mask=mask)
        core = np.nan_to_num(core, nan=-1.0, posinf=-1.0, neginf=-1.0)
        full = np.nan_to_num(full, nan=-1.0, posinf=-1.0, neginf=-1.0)
        # Retain a whole-coin resemblance requirement for core-only matches.
        scores = np.where(full >= .70, np.maximum(full, core), full)
        _, score, _, point = cv2.minMaxLoc(scores)
        if np.isfinite(score) and score > best[0]:
            best = (score, (x1 + point[0] + tw/2, y1 + point[1] + th/2))
    return best


class Helper:
    free_guard_enabled = True

    def __init__(self, preview=False):
        self.root = tk.Tk()
        self.preview = preview
        self.performance_enabled = True
        self.diagnostic_writer = DiagnosticWriter(BASE/'diagnostics')
        self.minute_calibration = MinuteCalibration()
        self.minute_calibration.load(BASE/'speed_calibration.json')
        self.calibration_requested = threading.Event()
        self._minute_loop_active = False
        self.root.title(f'{APP_NAME} v{APP_VERSION}' + (' · 界面预览' if preview else ''))
        icon = resource_path('resources/app.ico')
        if icon.exists():
            self.root.iconbitmap(str(icon))
        self.running = threading.Event()
        self.busy = False
        self.active_handle = None
        self.previous = {}
        self.templates = {}
        self.target_library = TargetLibrary(BASE, preset_path=None if preview else resource_path('resources/preset_templates'))
        self.item_library = ItemLibrary(BASE, preset_path=None if preview else resource_path('resources/preset_templates'))
        self.active_targets = []
        self.new_target_name = tk.StringVar()
        self.stats = {'cycles': 0, 'refreshes': 0, 'coins': 0}
        self.current_phase = 'idle'
        self.current_target_name = ''
        self.balance_reader = MoneyReader()
        self.purchase_policy = PurchasePolicy()
        self.balance = None
        self.balance_start = None
        self.balance_seen = ''
        self.balance_error = ''
        self.last_balance_read = 0.0
        self.status = tk.StringVar(value='选择目标干员，保持商店展开，按 F8 开始。')
        self.delay = tk.StringVar(value='0.85')
        self.threshold = tk.StringVar(value='0.93')
        self.limit = tk.StringVar(value='200')
        settings = load_settings()
        saved_target = settings.get('recovery_target_key')
        candidates = self.target_library.targets
        recovery_target = next((target for target in candidates if target.key == saved_target), None)
        if 'recovery_target_key' not in settings:
            recovery_target = next((target for target in candidates if target.enabled and target.replenishes_funds), None)
        self.set_recovery_target(recovery_target)
        self.emulator = EmulatorSettings.load(settings.get('emulator'), SIZE)
        self.balance_ocr_enabled = tk.BooleanVar(value=settings.get('balance_ocr_enabled', True) is not False)
        self.continue_on_coin_uncertainty = tk.BooleanVar(value=settings.get('continue_on_coin_uncertainty') is True)
        self.skip_uncertain_coins = self.continue_on_coin_uncertainty.get()
        self.purchase_policy.enabled = self.balance_ocr_enabled.get()
        self.timing = TimingSettings.load(settings)
        self.delay.set(str(self.timing.refresh_delay))
        self.drag_time = tk.StringVar(value=str(self.timing.drag_duration))
        self.action_multiplier = tk.StringVar(value=str(self.timing.action_wait_multiplier))
        self.funds_low = tk.StringVar(value=str(settings.get('funds_low', 20)))
        self.funds_resume = tk.StringVar(value=str(settings.get('funds_resume', 40)))
        self.purchase_policy.set_thresholds(int(self.funds_low.get()), int(self.funds_resume.get()))
        self.inventory_settings = InventorySettings.load(settings.get('inventory', {}))
        self.items_auto = tk.BooleanVar(value=self.inventory_settings.enabled)
        self.item_destroy_mode = tk.StringVar(value='选中后按 X' if self.inventory_settings.destroy_mode == 'key' else '拖到右下角')
        self.item_automation = ItemAutomation(self, self.item_library, self.inventory_settings, capture, find, patch_change)
        self._coin_observed = {}
        self.money_region = settings['money_region']
        self.free_region = settings.get('free_region', FREE_REGION)
        self.free_guard_enabled = settings.get('free_guard_enabled') is not False
        self.input_method = settings.get('input_method', 'sendinput')
        self.input_choice = tk.StringVar(value=('窗口消息（兼容）' if self.input_method == 'message'
                                               else '前台输入（推荐）'))
        self.sell_point = settings['sell_point']
        existing_profile = (BASE/'helper_settings.json').exists()
        self.sell_point_confirmed = settings.get('sell_point_confirmed', existing_profile)
        self.coin_target_confirmed = settings.get('coin_target_confirmed', existing_profile)
        self.auto_sell = tk.BooleanVar(value=settings.get('auto_sell', True))
        self.sell_enabled = self.auto_sell.get()
        self.coin_target = settings['coin_target']
        self.auto_collect = tk.BooleanVar(value=settings.get('auto_collect', True))
        self.collect_enabled = self.auto_collect.get()
        self.continuous = tk.BooleanVar(value=settings.get('continuous', True))
        self.loop_enabled = self.continuous.get()
        self.coin_position = tk.StringVar(value=f'金币拖入位置：{self.coin_target[0]}, {self.coin_target[1]}' +
                                         ('' if self.coin_target_confirmed else '（待设置）'))
        self.sell_position = tk.StringVar(value=f'固定卖出位置：{self.sell_point[0]}, {self.sell_point[1]}' +
                                         ('' if self.sell_point_confirmed else '（待设置）'))
        for name in ('wuyou', 'free', 'coin'):
            path = BASE / (name + '.png')
            if name in ('free', 'coin') and not path.exists():
                preset = resource_path(f'resources/preset_templates/{name}.png')
                path = preset if preset.exists() else resource_path(f'resources/{name}_default.png')
            if path.exists():
                self.templates[name] = cv2.imdecode(np.fromfile(path, dtype=np.uint8), 0)
        self.ui = HelperUI(self)
        if preview:
            self.status.set('当前为只读界面预览，正式版制作中；不会操作游戏或修改配置。')
        if self.target_library.load_error:
            self.status.set(self.target_library.load_error + '；请重新添加目标。')
        logger.info('助手启动：多目标自动循环，目录=%s，目标=%s，卖出位置=%s，金币目标=%s preview=%s',
                    BASE, [t.name for t in self.target_library.enabled()], self.sell_point, self.coin_target, preview)
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        if not preview:
            self.root.after(80, self.hotkeys)

    def say(self, text):
        logger.info(text)
        def update():
            self.status.set(text)
            if getattr(self, 'ui', None):
                self.ui.append_log(text)
        self.root.after(0, update)

    def save_settings(self):
        settings = {'sell_point': self.sell_point, 'input_method': self.input_method,
                    'auto_sell': self.auto_sell.get(), 'coin_target': self.coin_target,
                    'auto_collect': self.auto_collect.get(), 'continuous': self.continuous.get(),
                    'money_region': self.money_region, 'sell_point_confirmed': self.sell_point_confirmed,
                    'coin_target_confirmed': self.coin_target_confirmed}
        if hasattr(self, 'inventory_settings'):
            settings['inventory'] = self.inventory_settings.dump()
        policy = self.get_purchase_policy()
        settings['funds_low'], settings['funds_resume'] = policy.low_balance, policy.resume_balance
        settings['recovery_target_key'] = policy.recovery_target_key or ''
        settings.update(getattr(self, 'timing', TimingSettings()).dump())
        settings['balance_ocr_enabled'] = self.get_purchase_policy().enabled
        settings['free_region'] = getattr(self, 'free_region', FREE_REGION)
        settings['free_guard_enabled'] = self.free_guard_enabled
        settings['emulator'] = asdict(getattr(self, 'emulator', EmulatorSettings()))
        settings['continue_on_coin_uncertainty'] = getattr(self, 'skip_uncertain_coins', False)
        path = BASE / 'helper_settings.json'
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(settings, indent=2), encoding='utf-8')
        temporary.replace(path)
        self.target_library.save()

    def sync_item_settings(self, save=True):
        self.inventory_settings.enabled = self.items_auto.get()
        self.inventory_settings.destroy_mode = 'key' if self.item_destroy_mode.get().startswith('选中') else 'drag'
        if save:
            self.save_settings()

    def sync_timing_settings(self, save=False):
        if not hasattr(self, 'delay'):
            return True
        try:
            current = getattr(self, 'timing', TimingSettings())
            self.timing = TimingSettings(float(self.delay.get()),
                float(self.drag_time.get()) if hasattr(self, 'drag_time') else current.drag_duration,
                float(self.action_multiplier.get()) if hasattr(self, 'action_multiplier') else current.action_wait_multiplier)
        except (ValueError, TypeError) as error:
            self.status.set(str(error))
            return False
        if save:
            self.save_settings()
        return True

    def apply_timing_settings(self):
        if self.can_configure() and self.sync_timing_settings(save=True):
            t = self.timing
            self.say(f'速度已保存：刷新{t.refresh_delay:g}秒，拖拽{t.drag_duration:g}秒，动作等待×{t.action_wait_multiplier:g}。')

    def fill_recommended_speed(self):
        if not self.can_configure():
            return
        try:
            report = json.loads((BASE/'diagnostics/latest_performance.json').read_text(encoding='utf-8'))
            if not isinstance(report, dict):
                report = {}
        except (OSError, ValueError):
            report = {}
        t = recommend_timing(report, len(self.target_library.enabled()))
        self.delay.set(f'{t.refresh_delay:.2f}')
        self.drag_time.set(f'{t.drag_duration:.2f}')
        self.action_multiplier.set(f'{t.action_wait_multiplier:.2f}')
        self.say(f'已填入候选速度：{t.refresh_delay:.2f}秒 / {t.drag_duration:.2f}秒 / ×{t.action_wait_multiplier:.2f}。含10%余量，需实机试跑；点击“应用速度设置”保存。')

    def request_minute_calibration(self):
        if getattr(self, 'preview', False):
            return
        if not (self.continuous.get() and self.auto_sell.get() and self.auto_collect.get()):
            self.status.set('一分钟测速需要启用连续循环、自动卖出和自动收金币。')
            return
        if self.minute_calibration.progress()[0] == 'measuring':
            self.status.set('正在统计本分钟，F9可随时停止；完成后会生成建议。')
            return
        self.calibration_requested.set()
        self.say('已准备一分钟测速：按F8并切回游戏。沿用当前参数运行60秒，生成建议后继续循环，不自动改速。')

    def fill_measured_speed(self):
        if not self.can_configure():
            return
        report = self.minute_calibration.last_result
        if not report or not report.get('candidate'):
            self.status.set('还没有可用的一分钟测速建议；请先测速并采集足够样本。')
            return
        t = TimingSettings(**report['candidate'])
        self.delay.set(f'{t.refresh_delay:.2f}')
        self.drag_time.set(f'{t.drag_duration:.2f}')
        self.action_multiplier.set(f'{t.action_wait_multiplier:.2f}')
        self.say('已填入本机一分钟测速建议（含10%余量），可自行修改；点击“应用速度设置”或F8开始时保存。')

    def calibration_caption(self):
        state, elapsed = self.minute_calibration.progress()
        if state == 'measuring':
            return (f'本机测速：{elapsed:.0f}/60秒；保持游戏前台，参数保持原样。' if elapsed < 60 else
                    '一分钟统计已满，等待当前操作安全结束后生成报告。')
        if self.calibration_requested.is_set():
            return '测速已准备，按F8开始连续循环；F9可随时停止。'
        report = self.minute_calibration.last_result
        if report:
            average = report.get('mean_round_seconds')
            text = f'上次本机测速：60秒完成{report["completed_cycles"]}轮'
            if average:
                text += f'，平均{average:.2f}秒/轮（含搜索）'
            operation = report.get('mean_operation_seconds')
            projected = report.get('projected_round_seconds')
            if operation:
                text += f'\n买卖收金币平均{operation:.2f}秒'
            if projected:
                text += f'；理论候选{projected:.2f}秒/轮'
            candidate = report.get('candidate')
            if candidate:
                text += f'\n建议：刷新{candidate["refresh_delay"]:.2f}秒 / 拖拽{candidate["drag_duration"]:.2f}秒 / ×{candidate["action_wait_multiplier"]:.2f}'
            else:
                text += '\n样本不足，未生成参数建议。'
            if report.get('coverage') and not all(report['coverage'].values()):
                text += '\n样本不足的项目沿用原值，详见测速报告。'
            if state == 'interrupted':
                text += '\n本次测速中断，保留上次完整结果。'
            return text
        return '本机尚未完成测速。先点“统计一分钟”，再按F8；中途停止不生成新建议。'

    def publish_calibration(self, report):
        try:
            path = BASE/('speed_calibration.json' if report['complete'] else 'speed_calibration_partial.json')
            temporary = path.with_suffix('.tmp')
            temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            temporary.replace(path)
            if report['complete']:
                average = report.get('mean_round_seconds')
                projected = report.get('projected_round_seconds')
                text = ['本机一分钟测速（不自动应用参数）', f'有效统计：{report["measured_seconds"]:.0f}秒',
                    f'完成：{report["completed_cycles"]}轮，{report["coin_icons"]}处金币图标',
                    f'平均每轮含搜索：{average:.3f}秒' if average else '未完成整轮：平均每轮样本不足',
                    f'平均买卖收金币：{report["mean_operation_seconds"]:.3f}秒' if report.get('mean_operation_seconds') else '',
                    f'理论候选每轮：{projected:.3f}秒（假设动作一次成功）' if projected else '',
                    '当前参数：'+json.dumps(report['current'], ensure_ascii=False),
                    '建议参数：'+json.dumps(report['candidate'], ensure_ascii=False),
                    '各步骤平均毫秒：'+json.dumps({k: v['mean_ms'] for k, v in report['stages'].items()}, ensure_ascii=False),
                    *report['notes']]
                (BASE/'speed_calibration.txt').write_text('\n'.join(filter(None, text))+'\n', encoding='utf-8')
        except OSError:
            logger.exception('一分钟测速报告保存失败')
        if report['complete']:
            self.say(f'一分钟测速完成：{report["completed_cycles"]}轮。建议已生成，自动循环继续；暂停后可填入并自行修改。')
        else:
            logger.info('一分钟测速中断：仅统计%.2f秒，未替换上次完整结果。', report['measured_seconds'])

    def poll_minute_calibration(self):
        session = getattr(self, 'minute_calibration', None)
        if session is None:
            return
        if self.calibration_requested.is_set():
            self.calibration_requested.clear()
            session.start(getattr(self, 'timing', TimingSettings()), len(self.active_targets))
            PERFORMANCE.set_observer(session)
            self.say('开始本机一分钟测速；当前参数不变，满60秒后给出建议。')
        report = session.finish_if_due()
        if report is not None:
            PERFORMANCE.set_observer(None)
            self.publish_calibration(report)

    def wait_action(self, seconds):
        category = 'drag' if getattr(self, '_wait_tag', 'fixed') == 'drag' else 'scaled'
        return self.tagged_wait(getattr(self, 'timing', TimingSettings()).action_delay(seconds), category)

    def tagged_wait(self, seconds, category):
        previous = getattr(self, '_wait_tag', 'fixed')
        self._wait_tag = category
        try:
            return self.wait(seconds)
        finally:
            self._wait_tag = previous

    def sync_funds_settings(self, save=False):
        if not hasattr(self, 'funds_low'):
            return True
        try:
            self.get_purchase_policy().set_thresholds(int(self.funds_low.get()), int(self.funds_resume.get()))
        except (ValueError, TypeError) as error:
            self.status.set(str(error))
            return False
        if save:
            self.save_settings()
        return True

    def apply_funds_settings(self):
        if self.can_configure() and self.sync_funds_settings(save=True):
            policy = self.get_purchase_policy()
            self.say(f'资金保护已保存。低于{policy.low_balance}时只买已启用的补金币目标，达到{policy.resume_balance}后恢复其他购买。')

    def apply_free_guard(self, enabled):
        if not self.can_configure():
            return
        previous = self.free_guard_enabled
        self.free_guard_enabled = enabled
        try:
            self.save_settings()
        except OSError as error:
            # The settings file can already have been replaced before target saving fails.
            self.free_guard_enabled = load_settings().get('free_guard_enabled', previous) is not False
            self.say(f'保存设置失败，请检查 FREE 保护状态。{error}')
            return
        self.say('FREE 保护已开启，每次刷新前会确认免费。' if enabled else
                 'FREE 保护已关闭，自动刷新、重试和单次测试都可能消耗金币。')

    def apply_balance_ocr(self):
        if not self.can_configure():
            return
        policy = self.get_purchase_policy()
        policy.enabled = self.balance_ocr_enabled.get()
        policy.observe(None)
        self.balance = self.balance_start = None
        self.balance_seen = ''
        self.balance_error = '' if policy.enabled else '余额OCR已关闭，资金保护暂停。'
        self.save_settings()
        self.say('余额OCR已开启，将重新读取余额。' if policy.enabled else
                 '余额OCR已关闭，资金保护暂停；所有勾选目标仍可购买。遮挡金币需开启OCR验证。')

    def apply_coin_uncertainty(self):
        if self.can_configure():
            self.skip_uncertain_coins = self.continue_on_coin_uncertainty.get()
            self.save_settings()
            self.say('金币结果无法确认时将跳过本轮剩余收取。' if self.skip_uncertain_coins else
                     '金币结果无法确认时将暂停。')

    def prepare_items(self, handle):
        controller = getattr(self, 'item_automation', None)
        return (0, 0) if controller is None else controller.process_inventory(handle)

    def get_game_target(self):
        settings = getattr(self, 'emulator', EmulatorSettings())
        if not settings.enabled:
            return game_window()
        window = user32.FindWindowW(None, settings.title)
        if not window or not game_is_foreground(window):
            raise RuntimeError('请切回已绑定的模拟器窗口。标题变化后可重新绑定。')
        controller = AdbEmulator(settings, window, SIZE)
        controller.connect()
        return controller

    read_foreground_title = staticmethod(foreground_window_title)

    def emulator_requirements(self, sell=False, refresh=True):
        settings = getattr(self, 'emulator', EmulatorSettings())
        if not settings.enabled:
            return True
        if refresh and settings.refresh_point is None:
            self.status.set('请在“点位与设置”标记模拟器的黄色刷新按钮。')
            return False
        if sell and not settings.sell_key:
            self.status.set('请在“模拟器连接”填写已在模拟器中测试过的售出键。')
            return False
        return True

    def calibrate_emulator(self, task):
        if not self.can_configure():
            return
        if not self.emulator.enabled:
            self.status.set('请先在“模拟器连接”启用模拟器模式。')
            return
        self.calibrate(task)

    def start_item_task(self):
        if not self.can_configure():
            return
        if not self.sync_timing_settings(save=True):
            return
        self.sync_item_settings(save=False)
        self.input_method = 'message' if self.input_choice.get().startswith('窗口消息') else 'sendinput'
        controller = ItemAutomation(self, self.item_library, replace(self.inventory_settings, enabled=True), capture, find, patch_change)
        try:
            controller.validate()
        except ValueError as error:
            self.status.set(str(error))
            return
        self.busy = True
        self.running.set()
        self.status.set('2秒后仅处理已登记道具，请切回游戏；F9随时停止。')
        threading.Thread(target=self.run_item_task, args=(controller,), daemon=True).start()

    def run_item_task(self, controller):
        try:
            if not self.wait(2):
                return
            handle = self.get_game_target()
            self.active_handle = handle
            result = controller.process_inventory(handle)
            if result is not None:
                self.say(f'道具处理完成：使用{result[0]}件，销毁{result[1]}件。')
        except Exception as error:
            logger.exception('道具处理停止')
            self.say(str(error))
        finally:
            self.running.clear()
            self.active_handle = None
            self.busy = False
            self.current_phase = 'idle'

    def can_configure(self):
        if self.preview:
            self.status.set('界面预览不会操作游戏或修改配置。')
            return False
        if self.busy:
            self.status.set('请先停止，等待当前操作结束后再修改目标。')
            return False
        return True

    def add_operator(self):
        if not self.can_configure():
            return
        name = self.new_target_name.get().strip()
        if not name or len(name) > 40:
            self.status.set('先填写一个目标名称，用来区分框选的姓名模板。')
            return
        if any(t.name == name for t in self.target_library.targets):
            self.status.set('目标名称已存在。选中对应行，点击“重新框选”。')
            return
        self.calibrate('operator', {'key': None, 'name': name})

    def replace_operator(self):
        if not self.can_configure():
            return
        selected = self.target_table.selection()
        if not selected:
            self.status.set('先在目标列表中选中要重新框选的那一行。')
            return
        target = next(t for t in self.target_library.targets if t.key == selected[0])
        self.calibrate('operator', {'key': target.key, 'name': target.name})

    def remove_operator(self):
        if not self.can_configure():
            return
        selected = self.target_table.selection()
        if not selected:
            self.status.set('先选中要移出目标列表的那一行。')
            return
        self.target_library.remove(selected[0])
        if self.get_purchase_policy().recovery_target_key == selected[0]:
            self.set_recovery_target(None)
            self.save_settings()
        self.ui.refresh_targets()
        self.say('目标已移出列表，原模板图像仍保留在程序目录。')

    def set_recovery_target(self, target):
        policy = self.get_purchase_policy()
        policy.recovery_target_key = target.key if target else ''
        policy.recovery_target_name = target.name if target else ''

    def choose_recovery_target(self, clear=False):
        if not self.can_configure():
            return
        selected = self.target_table.selection()
        if not clear and not selected:
            self.status.set('请先在目标列表里选中一名干员。')
            return
        target = None if clear else next((t for t in self.target_library.targets if t.key == selected[0]), None)
        self.set_recovery_target(target)
        self.save_settings()
        self.ui.refresh_targets(selected=selected[0] if selected else None)
        self.say(f'已将 {target.name} 设为补金币目标。启用该目标后才能购买。' if target else
                 '已清除补金币目标。资金保护触发时会暂停购买，按当前设置刷新。')

    def on_target_click(self, event):
        if self.target_table.identify_column(event.x) != '#1':
            return
        key = self.target_table.identify_row(event.y)
        if not key:
            return
        if not self.can_configure():
            return 'break'
        target = next(t for t in self.target_library.targets if t.key == key)
        target.enabled = not target.enabled
        self.target_library.save()
        self.ui.refresh_targets(selected=key)
        return 'break'

    def find_operator(self, image, threshold):
        if not self.active_targets:
            if hasattr(self, 'item_automation') and self.inventory_settings.enabled:
                return None, -1., None
            raise RuntimeError('未选择目标干员，已停止。')
        policy = self.get_purchase_policy()
        matches = []
        for target in self.active_targets:
            if not policy.allows(target):
                logger.info('资金保护跳过：name=%s balance=%s mode=%s', target.name, policy.balance, policy.mode)
                continue
            score, point = self.match_operator(image, target, threshold)
            logger.info('目标识别：name=%s score=%.4f point=%s', target.name, score, point)
            matches.append((target, score, point))
        if not matches:
            return None, -1., None
        qualified = [match for match in matches if match[1] >= threshold]
        return min(qualified, key=lambda match: match[2][0]) if qualified else max(matches, key=lambda match: match[1])

    def match_operator(self, image, target, threshold):
        if target.name_anchor_y is None:
            return find(image, target.template, SHOP_REGION)
        return find_operator_context(image, target.template, target.name_anchor_y, threshold)

    def stop(self):
        self.running.clear()
        logger.info('已停止。')
        self.status.set('已停止。')

    def close(self):
        if getattr(self, '_closing', False):
            return
        self._closing = True
        self.running.clear()
        def finish():
            if self.busy:
                self.status.set('正在结束当前动作并释放输入，请稍候。')
                self.root.after(40, finish)
            else:
                writer = getattr(self, 'diagnostic_writer', None)
                if writer is not None:
                    writer.flush(2.)
                self.root.destroy()
        finish()

    def hotkeys(self):
        if self.running.is_set() and self.active_handle is not None:
            if not game_is_foreground(self.active_handle):
                self.stop()
                self.status.set('已暂停：游戏不在前台。切回游戏后按 F8 继续。')
        for key, callback in ((0x77, self.toggle), (0x78, self.stop)):
            down = bool(user32.GetAsyncKeyState(key) & 0x8000)
            if down and not self.previous.get(key, False):
                callback()
            self.previous[key] = down
        self.root.after(60, self.hotkeys)

    def calibrate(self, name, target=None):
        if self.preview:
            self.status.set('界面预览不会截图或操作游戏。')
            return
        if self.busy:
            self.status.set('请先停止，等待当前操作结束。')
            return
        self.root.withdraw()
        # Give the user time to bring the unobstructed game to the foreground.
        self.root.after(1800, lambda: self.select(name, target))

    def test_screenshot_file(self):
        if not self.can_configure():
            return
        filename = filedialog.askopenfilename(parent=self.root, title='选择游戏客户区截图',
            filetypes=[('截图', '*.png *.jpg *.jpeg *.bmp')])
        if not filename:
            return
        try:
            with Image.open(filename) as source:
                width, height = source.size
                if width < 600 or height < 400 or abs(width/height-SIZE[0]/SIZE[1]) > .12:
                    raise ValueError('请使用完整游戏客户区截图，裁掉桌面、窗口边框和黑边。')
                image = source.convert('RGB').resize(SIZE)
            report = self.screenshot_report(image)
        except (OSError, ValueError, Image.DecompressionBombError, RuntimeError) as error:
            messagebox.showerror('截图检测失败', str(error), parent=self.root)
            return
        messagebox.showinfo('离线截图识别结果', report, parent=self.root)

    def screenshot_report(self, image):
        score, _ = self.match_free(image)
        lines = [f'当前 FREE 位置：{"已识别" if score >= FREE_THRESHOLD else "未确认"}（{max(0., score):.3f} / {FREE_THRESHOLD:.2f}）']
        if score < FREE_THRESHOLD:
            wide_score, _ = find_free(image, region=FREE_CALIBRATION_AREA)
            if wide_score >= FREE_THRESHOLD:
                lines.append('商店右侧其他位置检测到 FREE。请在游戏里用“重新框选”校准位置。')
            else:
                lines.append('商店右侧未识别到 FREE。请检查截图是否实际显示免费次数。')
        threshold = float(self.threshold.get())
        if not .85 <= threshold <= .99:
            raise ValueError('请把干员识别阈值设为0.85～0.99。')
        for target in self.target_library.enabled():
            if target.template is None:
                lines.append(f'{target.name}：缺少有效模板')
                continue
            result, _ = self.match_operator(image, target, threshold)
            lines.append(f'{target.name}：{"已识别" if result >= threshold else "未确认"}（{result:.3f} / {threshold:.2f}）')
        if self.templates.get('coin') is not None:
            coin, _ = find_coin(image, self.templates['coin'], self.inventory_settings.region)
            lines.append(f'地面金币：{"已识别" if coin >= COIN_THRESHOLD else "未确认"}（{coin:.3f} / {COIN_THRESHOLD:.2f}）')
        return '\n'.join(lines)

    def match_free(self, image):
        region = getattr(self, 'free_region', FREE_REGION)
        if region == FREE_REGION:
            return find_free(image, self.templates.get('free'))
        return find_free(image, region=region)

    def select(self, name, target=None):
        try:
            handle = self.get_game_target()
            shot = capture(handle)
        except Exception as error:
            self.root.deiconify()
            messagebox.showerror('截图失败', str(error))
            return
        top = tk.Toplevel(self.root)
        titles = {'sell': '点击固定卖出位置', 'coin_target': '点击金币要拖入的干员身体中心',
                  'coin': '框选地面金币本体', 'wuyou': '框选乌有姓名', 'free': '框住右侧完整 FREE 字样，可包含次数',
                  'operator': '框选干员姓名：' + (target['name'] if target else ''),
                  'money': '框选右下角金币余额数字，不包含图标',
                  'item_shop': '框选商店道具名称', 'item_icon': '框选道具栏内图标',
                  'inventory_region': '框选整排道具栏区域', 'discard': '点击右下角销毁位置',
                  'emulator_refresh': '点击黄色“刷新”按钮中心',
                  'emulator_preview': '查看模拟器截图，按 Esc 关闭',
                  'inventory_slots': '逐个点击道具栏格中心，按 Enter 保存'}
        title = titles[name]
        if name in ('emulator_preview', 'emulator_refresh') and isinstance(handle, AdbEmulator):
            title += f'（{handle.serial}，{handle.raw_size[0]}×{handle.raw_size[1]}）'
        top.title('在静态截图上' + title + '；Esc取消')
        scale = min(1.0, (top.winfo_screenwidth() - 80) / SIZE[0], (top.winfo_screenheight() - 140) / SIZE[1])
        width, height = int(SIZE[0] * scale), int(SIZE[1] * scale)
        canvas = tk.Canvas(top, width=width, height=height, cursor='crosshair', highlightthickness=0)
        canvas.pack()
        preview = ImageTk.PhotoImage(shot.resize((width, height)))
        canvas.create_image(0, 0, image=preview, anchor='nw')
        canvas.image = preview
        start = []
        rectangle = []
        slot_points = []

        def cancel(event=None):
            top.destroy()
            self.root.deiconify()

        def press(event):
            if name == 'emulator_preview':
                return
            if name == 'emulator_refresh':
                point = (round(event.x / scale), round(event.y / scale))
                if not (1100 <= point[0] < SIZE[0] and 450 <= point[1] < 825):
                    messagebox.showerror('重新选择', '请点击商店右侧黄色“刷新”按钮。', parent=top)
                    return
                self.emulator = replace(self.emulator, refresh_point=point)
                self.save_settings()
                cancel()
                self.status.set('模拟器刷新按钮已保存。刷新时按 FREE 保护设置执行。')
                return
            if name in ('discard', 'inventory_slots'):
                point = (round(event.x/scale), round(event.y/scale))
                if name == 'discard':
                    if not (1250 <= point[0] < SIZE[0] and 700 <= point[1] < SIZE[1]):
                        messagebox.showerror('重新选择', '请点击右下角的销毁区位置。', parent=top)
                        return
                    self.inventory_settings.discard_point = point
                    self.save_settings()
                    cancel()
                    self.ui.items.refresh()
                    return
                x1, y1, x2, y2 = self.inventory_settings.region
                if not (x1 <= point[0] < x2 and y1 <= point[1] < y2):
                    messagebox.showerror('重新选择', '请点击已框选道具栏区域内的格子中心。', parent=top)
                    return
                if len(slot_points) < 24 and not any(abs(point[0]-p[0])+abs(point[1]-p[1]) < 15 for p in slot_points):
                    slot_points.append(point)
                    canvas.create_oval(event.x-6, event.y-6, event.x+6, event.y+6, outline='#E7B45A', width=2)
                    canvas.create_text(event.x, event.y-14, text=str(len(slot_points)), fill='#E7B45A')
                return
            if name in ('sell', 'coin_target'):
                point = (round(event.x / scale), round(event.y / scale))
                if not (0 <= point[0] < SIZE[0] and 150 <= point[1] < 730):
                    messagebox.showerror('重新选择', '请点击商店卡片上方的干员身体中心。', parent=top)
                    return
                if name == 'coin_target':
                    self.coin_target = point
                    self.coin_target_confirmed = True
                    self.save_settings()
                    self.coin_position.set(f'金币拖入干员位置：{point[0]}, {point[1]}')
                    logger.info('已设置金币拖入位置：%s', point)
                    cancel()
                    self.status.set('金币拖入的干员位置已保存。')
                    return
                self.sell_point = point
                self.sell_point_confirmed = True
                self.save_settings()
                self.sell_position.set(f'固定卖出位置：{point[0]}, {point[1]}')
                logger.info('已设置固定卖出位置：%s', point)
                cancel()
                self.status.set('固定卖出位置已保存。买入后会先选中此处，再触发售出。')
                return
            start[:] = [event.x, event.y]
            if rectangle:
                canvas.delete(rectangle.pop())
            rectangle.append(canvas.create_rectangle(event.x, event.y, event.x, event.y, outline='red', width=2))

        def move(event):
            if start:
                canvas.coords(rectangle[0], *start, event.x, event.y)

        def release(event):
            if not start:
                return
            x1, x2 = sorted((round(start[0] / scale), round(event.x / scale)))
            y1, y2 = sorted((round(start[1] / scale), round(event.y / scale)))
            region = (max(0, x1), max(0, y1), min(SIZE[0], x2), min(SIZE[1], y2))
            if name == 'inventory_region':
                if x2-x1 < 40 or y2-y1 < 25:
                    return
                self.inventory_settings.region = region
                self.inventory_settings.slots = [p for p in self.inventory_settings.slots if x1 <= p[0] < x2 and y1 <= p[1] < y2]
                self.save_settings()
                cancel()
                self.ui.items.refresh()
                return
            if name == 'free':
                try:
                    location = calibrate_free_region(shot, region)
                except ValueError as error:
                    messagebox.showerror('FREE 未确认', str(error), parent=top)
                    return
                previous = self.free_region
                self.free_region = location
                try:
                    self.save_settings()
                except OSError as error:
                    self.free_region = previous
                    messagebox.showerror('保存失败', str(error), parent=top)
                    return
                cancel()
                self.say('FREE 位置已通过文字验证并保存。')
                return
            max_width, max_height = (300, 80) if name in ('operator', 'money', 'item_shop') else (150, 150) if name == 'item_icon' else (150, 70)
            if x2 - x1 < 15 or y2 - y1 < 12 or x2 - x1 > max_width or y2 - y1 > max_height:
                messagebox.showerror('重新框选', f'请紧贴文字框选，宽15～{max_width}、高12～{max_height}像素。', parent=top)
                return
            if name == 'money':
                self.money_region = region
                self.save_settings()
                cancel()
                self.say('金币余额区域已保存。可在运行面板单独读取一次验证。')
                return
            bounds = OPERATOR_CONTEXT_REGION if name == 'operator' else SHOP_REGION
            if name in ('operator', 'item_shop') and not (bounds[0] <= x1 < x2 <= bounds[2] and
                                           bounds[1] <= y1 < y2 <= bounds[3]):
                messagebox.showerror('区域不符', '请框选卡片底部的名称。干员可带姓名上方一小行文字，请避开头像与动画边框。', parent=top)
                return
            if name == 'wuyou' and y1 < 880:
                messagebox.showerror('区域不符', '请框选商店底部“乌有”姓名。', parent=top)
                return
            if name == 'coin' and not (COIN_REGION[0] <= x1 < x2 <= COIN_REGION[2] and
                                       COIN_REGION[1] <= y1 < y2 <= COIN_REGION[3]):
                messagebox.showerror('区域不符', '请框选战场最下方一排空格上的金币本体，避开闪光。', parent=top)
                return
            template = gray(shot.crop(region))
            if float(template.std()) < 12:
                messagebox.showerror('重新框选', '框选区域缺少文字细节。', parent=top)
                return
            if name in ('item_shop', 'item_icon'):
                ix1, iy1, ix2, iy2 = self.inventory_settings.region
                if name == 'item_icon' and not (ix1 <= x1 < x2 <= ix2 and iy1 <= y1 < y2 <= iy2):
                    messagebox.showerror('区域不符', '请框选道具栏内的图标，必要时先调整道具栏区域。', parent=top)
                    return
                try:
                    self.item_library.replace(target['key'], 'shop' if name == 'item_shop' else 'icon', template)
                except (OSError, ValueError) as error:
                    messagebox.showerror('保存失败', str(error), parent=top)
                    return
                cancel()
                self.ui.items.refresh(target['key'])
                self.say('已保存道具'+('商店名称' if name == 'item_shop' else '栏位图标')+'模板。')
                return
            if name == 'operator':
                anchor = SHOP_NAME_CENTER_Y-y1 if y1 < 928 else None
                if anchor is not None and (y2 < SHOP_NAME_CENTER_Y+6 or
                        float(template[anchor-10:anchor+7].std()) < 12):
                    messagebox.showerror('请包含完整姓名', '框选上方文字时，下缘仍要覆盖完整姓名。', parent=top)
                    return
                try:
                    if target['key']:
                        saved = self.target_library.replace(target['key'], template, name_anchor_y=anchor)
                    else:
                        saved = self.target_library.add(target['name'], template, name_anchor_y=anchor)
                except (OSError, ValueError) as error:
                    messagebox.showerror('无法保存目标', str(error), parent=top)
                    return
                cancel()
                self.new_target_name.set('')
                self.ui.refresh_targets(selected=saved.key)
                self.say(f'已记录目标“{saved.name}”。可在启用列同时勾选多个干员。')
                return
            self.templates[name] = template
            cv2.imencode('.png', template)[1].tofile(BASE / (name + '.png'))
            cancel()
            self.status.set({'wuyou': '乌有姓名', 'coin': '金币模板'}[name] + '已记录。')

        canvas.bind('<ButtonPress-1>', press)
        canvas.bind('<B1-Motion>', move)
        canvas.bind('<ButtonRelease-1>', release)
        def finish_slots(_event=None):
            if not slot_points:
                return
            self.inventory_settings.slots = slot_points.copy()
            self.save_settings()
            cancel()
            self.ui.items.refresh()
        if name == 'inventory_slots':
            top.bind('<Return>', finish_slots)
        top.bind('<Escape>', cancel)
        top.protocol('WM_DELETE_WINDOW', cancel)
        top.lift()
        top.focus_force()

    def toggle(self):
        if getattr(self, 'preview', False):
            self.status.set('预览模式不启动自动操作。')
            return
        if self.running.is_set():
            self.stop()
            return
        if self.busy:
            return
        targets = self.target_library.enabled()
        if not self.sync_funds_settings():
            return
        if not self.sync_timing_settings():
            return
        if not targets and not (getattr(self, 'items_auto', None) and self.items_auto.get() and any(t.can_buy for t in self.item_library.targets)):
            self.status.set('请在“目标干员”页添加姓名模板，并勾选至少一个目标。')
            return
        missing = [t.name for t in targets if t.template is None]
        if missing:
            self.status.set('以下目标缺少有效模板，请重新框选或停用：' + '、'.join(missing))
            return
        self.active_targets = list(targets)
        try:
            delay, threshold, limit = float(self.delay.get()), float(self.threshold.get()), int(self.limit.get())
            if not (0.01 <= delay <= 10 and 0.85 <= threshold <= 0.99 and 1 <= limit <= 10000):
                raise ValueError()
        except ValueError:
            self.status.set('等待秒数0.01～10，阈值0.85～0.99，刷新次数1～10000。')
            return
        self.input_method = 'message' if self.input_choice.get().startswith('窗口消息') else 'sendinput'
        self.sell_enabled = self.auto_sell.get()
        self.collect_enabled = self.auto_collect.get()
        self.loop_enabled = self.continuous.get()
        if not self.emulator_requirements(sell=self.sell_enabled):
            return
        if self.loop_enabled and not (self.sell_enabled and self.collect_enabled):
            self.status.set('连续循环需要勾选自动卖出和自动收金币；单步操作请取消“连续循环”。')
            return
        if self.sell_enabled and not self.sell_point_confirmed:
            self.status.set('首次使用请在“点位与设置”中设置固定卖出位置。')
            return
        if self.collect_enabled and not self.coin_target_confirmed:
            self.status.set('首次使用请在“点位与设置”中设置金币拖入的干员位置。')
            return
        if self.sell_enabled and self.collect_enabled and self.templates.get('coin') is None:
            self.status.set('缺少金币模板，请先点⑤框选地面金币。')
            return
        self.save_settings()
        if hasattr(self, 'item_automation'):
            self.sync_item_settings(save=False)
            try:
                self.item_automation.validate()
            except ValueError as error:
                self.status.set(str(error))
                return
        self.busy = True
        self.running.set()
        self.status.set('2秒后开始，请切回游戏；F9随时停止。')
        logger.info('开始自动模式：input=%s delay=%s threshold=%s limit=%s auto_sell=%s sell_point=%s continuous=%s',
                    self.input_method, delay, threshold, limit, self.sell_enabled, self.sell_point, self.loop_enabled)
        threading.Thread(target=self.run, args=(delay, threshold, limit), daemon=True).start()

    def test_refresh(self):
        if getattr(self, 'preview', False):
            return
        if self.busy:
            self.status.set('请先停止，等待当前操作结束。')
            return
        if not self.emulator_requirements():
            return
        if not self.sync_timing_settings(save=True):
            return
        self.busy = True
        self.input_method = 'message' if self.input_choice.get().startswith('窗口消息') else 'sendinput'
        self.running.set()
        prompt = '5秒后尝试一次免费刷新' if self.free_guard_enabled else '5秒后刷新一次，可能消耗金币'
        self.status.set(prompt + '，请切回游戏，F9随时停止。')
        threading.Thread(target=self.run_refresh_test, daemon=True).start()

    def run_refresh_test(self):
        try:
            if not self.wait(5):
                return
            handle = self.get_game_target()
            self.active_handle = handle
            before = self.ensure_free(handle)
            if before is None:
                return
            if not self.refresh(handle) or not self.verify_refresh(handle, before, getattr(self, 'timing', TimingSettings()).refresh_delay, save=True, max_attempts=1):
                return
            label = '模拟器刷新' if isinstance(handle, AdbEmulator) else 'D'
            self.say(f'{label}测试完成：已确认商店卡面变化，自动暂停，未购买。')
        except Exception as error:
            logger.exception('单次D测试失败')
            self.say(str(error))
        finally:
            self.running.clear()
            self.active_handle = None
            self.busy = False

    def ensure_free(self, handle, image=None):
        """Keep a pre-refresh frame for change detection even when FREE checking is off."""
        if not self.running.is_set():
            return None
        frame = capture(handle) if image is None else image
        if not self.free_guard_enabled:
            return frame if self.running.is_set() else None
        scores = []
        for attempt in range(FREE_CHECK_FRAMES):
            if not self.running.is_set():
                return None
            score, point = self.match_free(frame)
            scores.append(float(score))
            logger.info('FREE刷新前复核：frame=%s/%s score=%.4f threshold=%.2f point=%s',
                        attempt+1, FREE_CHECK_FRAMES, score, FREE_THRESHOLD, point)
            if score >= FREE_THRESHOLD:
                return frame
            if attempt == 0:
                self.say('FREE 暂未识别，等待标记稳定后自动复核。')
            if attempt+1 < FREE_CHECK_FRAMES:
                if not self.wait_action(.15):
                    return None
                frame = capture(handle)
        self.save_free_diagnostics(frame, scores)
        skipped = '未点击刷新' if isinstance(handle, AdbEmulator) else '未发送 D'
        raise RuntimeError(f'已连续复核{FREE_CHECK_FRAMES}帧，仍未确认 FREE（最高{max(scores):.3f}），'
                           f'已暂停，{skipped}。请检查免费次数或 FREE 文字区域，详见 diagnostics/latest_free.png。')

    def save_free_diagnostics(self, frame, scores):
        folder = BASE/'diagnostics'
        folder.mkdir(exist_ok=True)
        region = getattr(self, 'free_region', FREE_REGION)
        frame.crop(region).save(folder/'latest_free.png')
        (folder/'latest_free.json').write_text(json.dumps({
            'scores': scores, 'threshold': FREE_THRESHOLD, 'region': region,
            'time': time.strftime('%Y-%m-%d %H:%M:%S')}, ensure_ascii=False, indent=2), encoding='utf-8')

    @measured_action('refresh_ready')
    def verify_refresh(self, handle, before, delay, save=False, max_attempts=3, search_threshold=None):
        refresh_label = '按钮刷新' if isinstance(handle, AdbEmulator) else 'D刷新'
        # The caller has already sent the first D. Retries share the run's limit.
        self.refresh_attempts = 1
        for attempt in range(1, max_attempts + 1):
            if not self.tagged_wait(delay, 'refresh'):
                return False
            after = capture(handle)
            change = shop_change(before, after)
            if change < 8:
                # Wait for a late response before deciding to resend D.
                if not self.wait_action(0.6):
                    return False
                after = capture(handle)
                change = shop_change(before, after)
            logger.info('%s结果：input=%s 尝试=%s/%s 卡面差异=%.3f',
                        refresh_label, self.input_method, attempt, max_attempts, change)
            if change >= 8 or attempt == max_attempts:
                break
            if not self.running.is_set():
                return False
            if search_threshold is not None:
                _, score, _ = self.find_operator(after, search_threshold)
                controller = getattr(self, 'item_automation', None)
                hint = max(.80, search_threshold-.07)
                if score >= hint or (controller and controller.find_purchase(after, hint)):
                    self.say('发现疑似目标，停止重试 D，返回多帧复核。')
                    self._shop_snapshot = (time.monotonic(), handle, after)
                    return 'rescan'
            checked = self.ensure_free(handle, after)
            if checked is None:
                return False
            if checked is not after:
                # A delayed refresh may finish while waiting for the label.
                after = checked
                change = shop_change(before, after)
                if change >= 8:
                    break
            self.say(f'商店暂未变化，正在重试{refresh_label}（第{attempt+1}/{max_attempts}次）。')
            self.refresh_attempts += 1
            if not self.refresh(handle):
                return False
        if save or change < 8:
            folder = BASE / 'diagnostics'
            folder.mkdir(exist_ok=True)
            stamp = time.strftime('%Y%m%d_%H%M%S') + '_' + self.input_method
            before.save(folder / (stamp + '_before.png'))
            after.save(folder / (stamp + '_after.png'))
        if change < 8:
            raise RuntimeError(f'{refresh_label}已尝试{self.refresh_attempts}次，商店仍未确认变化（差异{change:.1f}），自动暂停。'
                               '详见 helper.log 和 diagnostics。')
        self._shop_snapshot = (time.monotonic(), handle, after)
        return True

    def next_shop_frame(self, handle):
        cached = getattr(self, '_shop_snapshot', None)
        self._shop_snapshot = None
        items = getattr(self, 'inventory_settings', None)
        if cached and cached[1] == handle and time.monotonic()-cached[0] <= .25 and not (items and items.enabled):
            if not game_is_foreground(handle):
                raise RuntimeError('已暂停：游戏不在前台。')
            return cached[2]
        return capture(handle)

    @PERFORMANCE.measure('wait')
    def wait(self, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if not self.running.is_set():
                return False
            if self.active_handle is not None:
                if not game_is_foreground(self.active_handle):
                    raise RuntimeError('已暂停：游戏不在前台。切回游戏后按 F8 继续。')
            time.sleep(min(.01, max(0., deadline-time.monotonic())))
        return self.running.is_set()

    def click(self, handle, point, count=1):
        if not self.running.is_set():
            return False
        if isinstance(handle, AdbEmulator):
            taps = handle.settings.buy_taps if count == 2 else count
            for index in range(taps):
                if index and not self.wait_action(.08):
                    return False
                if not self.running.is_set() or not game_is_foreground(handle):
                    return False
                handle.tap(point)
            return self.running.is_set()
        if user32.GetForegroundWindow() != handle:
            raise RuntimeError('已暂停：游戏不在前台。')
        x, y, w, h = geometry(handle)
        cx, cy = round(point[0] * w / SIZE[0]), round(point[1] * h / SIZE[1])
        if not user32.SetCursorPos(x + cx, y + cy):
            raise RuntimeError('无法定位鼠标，已暂停。')
        if not self.running.is_set() or user32.GetForegroundWindow() != handle:
            return False
        lparam = (cx & 0xFFFF) | ((cy & 0xFFFF) << 16)
        message_mode = self.input_method == 'message'
        if message_mode:
            # MaaFramework PostMessageWithCursorPos: align the real cursor AND
            # address the mouse messages to the game's client coordinates.
            window_message(handle, 0x0006, 1, post=True)  # WM_ACTIVATE / WA_ACTIVE
            if not self.wait_action(0.01):
                return False
            window_message(handle, 0x0200, 0, lparam, post=True)  # WM_MOUSEMOVE
        for index in range(count):
            if not self.running.is_set() or user32.GetForegroundWindow() != handle:
                return False
            if message_mode:
                window_message(handle, 0x0201, 1, lparam, post=True)  # WM_LBUTTONDOWN
            else:
                mouse_event(0x0002)
            try:
                if not self.wait_action(0.05):
                    return False
            finally:
                if message_mode:
                    window_message(handle, 0x0202, 0, lparam, post=True)  # WM_LBUTTONUP
                else:
                    mouse_event(0x0004)
            if index + 1 < count and not self.wait_action(0.08):
                return False
        return True

    @measured_action('drag')
    def drag(self, handle, start, end, duration=None):
        """MAA-style down -> paced moves -> up, with an unconditional release."""
        if not self.running.is_set():
            return False
        if not game_is_foreground(handle):
            raise RuntimeError('已暂停：游戏不在前台，未拖拽。')
        if not all(0 <= p[0] < SIZE[0] and 0 <= p[1] < SIZE[1] for p in (start, end)):
            raise RuntimeError('拖拽坐标超出游戏客户区。')
        duration = getattr(self, 'timing', TimingSettings()).drag_duration if duration is None else duration
        TimingSettings.validate(duration, .01, 5., '拖拽时长')
        if isinstance(handle, AdbEmulator):
            handle.swipe(start, end, duration)
            return self.running.is_set()
        settle = min(1., duration/.65)
        original = geometry(handle)
        x, y, w, h = original
        message_mode = self.input_method == 'message'
        last_client = [round(start[0]*w/SIZE[0]), round(start[1]*h/SIZE[1])]

        def move(point, held):
            if not self.running.is_set():
                return False
            if user32.GetForegroundWindow() != handle or user32.IsIconic(handle):
                raise RuntimeError('已暂停：拖拽中切出游戏。')
            if geometry(handle) != original:
                raise RuntimeError('拖拽中游戏窗口位置或尺寸发生变化，已停止。')
            cx, cy = round(point[0]*w/SIZE[0]), round(point[1]*h/SIZE[1])
            if message_mode:
                if not user32.SetCursorPos(x+cx, y+cy):
                    raise RuntimeError('无法移动鼠标，已停止拖拽。')
                window_message(handle, 0x0200, 1 if held else 0,
                               (cx & 0xFFFF) | ((cy & 0xFFFF) << 16), post=True)
            else:
                absolute_mouse_move(x+cx, y+cy)
            last_client[:] = [cx, cy]
            return True

        if message_mode:
            window_message(handle, 0x0006, 1, post=True)
        if not move(start, False) or not self.wait_action(0.08*settle):
            return False
        try:
            if not self.running.is_set() or user32.GetForegroundWindow() != handle:
                return False
            if message_mode:
                window_message(handle, 0x0201, 1, last_client[0] | (last_client[1] << 16), post=True)
            else:
                mouse_event(0x0002)
            if not self.wait_action(0.12*settle):
                return False
            steps = max(2, round(duration/0.025))
            started = time.monotonic()
            for index in range(1, steps+1):
                progress = index/steps
                eased = progress*progress*(3-2*progress)
                point = (start[0] + (end[0]-start[0])*eased,
                         start[1] + (end[1]-start[1])*eased)
                if not self.wait(max(0, started+duration*progress-time.monotonic())):
                    return False
                if not move(point, True):
                    return False
            if not self.wait_action(0.12*settle):
                return False
        finally:
            # Also release on F9, lost focus, a moved window or an input error.
            if message_mode:
                window_message(handle, 0x0202, 0, last_client[0] | (last_client[1] << 16), post=True)
            else:
                mouse_event(0x0004)
        logger.info('金币拖拽已发送：%s -> %s，时长=%.2f input=%s', start, end, duration, self.input_method)
        return self.running.is_set()

    def start_coin_task(self):
        if getattr(self, 'preview', False):
            return
        if self.busy:
            self.status.set('请先停止，等待当前操作结束。')
            return
        if self.templates.get('coin') is None:
            self.status.set('请先点⑤框选地面金币。')
            return
        if not self.sync_timing_settings(save=True):
            return
        self.input_method = 'message' if self.input_choice.get().startswith('窗口消息') else 'sendinput'
        self.save_settings()
        self.busy = True
        self.running.set()
        self.status.set('5秒后仅收金币，请切回游戏；F9随时停止。')
        threading.Thread(target=self.run_coin_task, daemon=True).start()

    def run_coin_task(self):
        self.balance_start = None
        self.current_phase = 'starting'
        try:
            if not self.wait(5):
                return
            handle = self.get_game_target()
            self.active_handle = handle
            count = self.collect_coins(handle)
            if count is not None:
                self.say(f'收金币结束：已确认{count}处金币图标消失，自动暂停。')
        except Exception as error:
            logger.exception('收金币停止')
            self.say(str(error))
        finally:
            self.running.clear()
            self.active_handle = None
            self.busy = False
            self.current_phase = 'idle'

    def collect_coins(self, handle):
        self.current_phase = 'collect'
        self.coin_step_skipped = False
        template = self.templates.get('coin')
        if template is None:
            raise RuntimeError('缺少金币模板，请先点⑤框选地面金币。')
        count = 0
        first = None
        seed = getattr(self, '_coin_seed', None)
        self._coin_seed = None
        items = getattr(self, 'inventory_settings', None)
        pending = deque(seed[2] if seed and seed[1] == handle and time.monotonic()-seed[0] <= .35
                        and not (items and items.enabled) else [])
        while self.running.is_set():
            # One dark/glint frame is not evidence that the ground is empty.
            for frame in range(COIN_SCAN_FRAMES):
                if not self.running.is_set():
                    return None
                if pending:
                    before = pending.popleft()
                else:
                    if frame and not self.wait_action(.12):
                        return None
                    before = capture(handle)
                self.read_balance(before)
                if first is None:
                    first = before
                hit = self.coin_detection(before, template)
                score, point = hit.score, hit.center
                if point is not None and score >= COIN_THRESHOLD:
                    break
            logger.info('金币识别：score=%.4f point=%s target=%s', score, point, self.coin_target)
            if point is None or score < COIN_THRESHOLD:
                if any(time.monotonic()-stamp < 30 for _, stamp in getattr(self, '_coin_observed', {}).values()):
                    return self.finish_uncertain_coins(count, first, before, '刚才记录的金币可能被完全遮挡，请调整干员站位。')
                if count:
                    self.save_coin_diagnostics(first, before)
                return count
            if count >= 20:
                raise RuntimeError('本轮已收取20处金币，达到上限，自动暂停。')
            cx, cy = map(round, point)
            local = (max(0, cx-40), max(0, cy-40), min(SIZE[0], cx+40), min(SIZE[1], cy+40))
            for frame in range(COIN_CONFIRM_FRAMES):
                if not self.wait_action(.12):
                    return None
                confirm = capture(handle)
                stable_hit = self.coin_detection(confirm, template, local)
                again, stable_point = stable_hit.score, stable_hit.center
                logger.info('金币多帧复核：frame=%s score=%.4f point=%s', frame+1, again, stable_point)
                if again >= COIN_THRESHOLD and stable_point is not None and max(
                        abs(point[0]-stable_point[0]), abs(point[1]-stable_point[1])) <= 12:
                    break
            else:
                return self.finish_uncertain_coins(count, before, confirm, '金币位置仍在变化或持续闪烁，5帧内未能复核同一位置，未拖拽。')
            amount_before = None
            if stable_hit.partial or (self.get_purchase_policy().enabled and hasattr(self, 'balance_reader')):
                amount_before = self.read_balance(confirm, force=True)
                if not self.get_purchase_policy().enabled or not self.get_purchase_policy().valid:
                    amount_before = None
            if stable_hit.partial and amount_before is None:
                return self.finish_uncertain_coins(count, before, confirm, '遮挡金币需读取可信余额验证收取，请开启OCR并检查余额区域。')
            if not self.drag(handle, stable_hit.grab, self.coin_target):
                return None
            if not self.wait_action(0.6):
                return None
            px, py = map(round, stable_point)
            region = (max(0, px-35), max(0, py-35), min(SIZE[0], px+35), min(SIZE[1], py+35))
            absent = present = 0
            clear_frames = []
            first_gain = None
            same_slot_refilled = False
            for frame in range(COIN_RESULT_FRAMES):
                if frame and not (self.wait_action(.14) if present < 2 else self.wait(.12)):
                    return None
                after = capture(handle)
                remaining = self.coin_detection(after, template, region).score
                if remaining >= .8:
                    present += 1
                    absent = 0
                    clear_frames.clear()
                else:
                    absent += 1
                    clear_frames.append(after)
                logger.info('金币拖拽后多帧检查：frame=%s score=%.4f 连续未见=%s 仍在=%s',
                            frame+1, remaining, absent, present)
                if absent >= COIN_ABSENT_FRAMES:
                    break
                if amount_before is not None and remaining >= .8 and present >= 2:
                    amount = self.read_balance(after, force=True)
                    # A remaining icon alone cannot distinguish a failed drag from
                    # a replacement coin. Require corroborated, plausible income.
                    if (amount is not None and self.get_purchase_policy().valid and
                            1 <= amount-amount_before <= 3):
                        if amount == first_gain:
                            same_slot_refilled = True
                            break
                        first_gain = amount
                    else:
                        first_gain = None
                else:
                    first_gain = None
            if not self.running.is_set():
                return None
            if not same_slot_refilled:
                amount_after = self.read_balance(after, force=True)
                if absent < COIN_ABSENT_FRAMES:
                    return self.finish_uncertain_coins(count, before, after,
                        '拖拽后多帧检查未确认金币消失或余额增加，未重复拖拽。请检查金币拖入点位。')
                if stable_hit.partial and (amount_after is None or not self.get_purchase_policy().valid or amount_after <= amount_before):
                    return self.finish_uncertain_coins(count, before, after, '遮挡金币拖拽后未确认余额增加，未重复操作。')
            self._coin_observed = {k: value for k, value in getattr(self, '_coin_observed', {}).items()
                                   if math.dist(value[0], stable_point) >= 30}
            count += 1
            # These are five distinct, already captured full frames. Inspect the
            # whole inventory in them before taking five redundant new pictures.
            pending = deque(clear_frames[-COIN_SCAN_FRAMES:])
            if same_slot_refilled:
                pending.clear()
                self.say(f'已确认本次金币入账，原格仍有金币。重新识别下一枚（本轮已收{count}枚）。')
            else:
                self.say(f'已确认{count}处金币图标消失，继续查找地面金币。')
        return None

    def finish_uncertain_coins(self, count, before, after, reason):
        may_continue = getattr(self, 'loop_enabled', False) and getattr(self, 'skip_uncertain_coins', False)
        self.save_coin_diagnostics(before, after, failed=True, continued=may_continue)
        if not self.running.is_set():
            return None
        if may_continue:
            self._coin_observed = {}
            self.coin_step_skipped = True
            self.say(reason+' 已跳过本轮剩余金币，继续循环。')
            return count
        raise RuntimeError(reason+' 已暂停。')

    def coin_detection(self, image, template, region=None):
        settings = getattr(self, 'inventory_settings', None)
        region = region or (settings.region if settings else COIN_REGION)
        score, point = find_coin(image, template, region)
        if not hasattr(self, '_coin_observed'):
            self._coin_observed = {}
        now = time.monotonic()
        gx1, gy1, gx2, gy2 = settings.region if settings else COIN_REGION
        self._coin_observed = {k: value for k, value in self._coin_observed.items()
                               if now-value[1] < 30 and gx1 <= value[0][0] < gx2 and gy1 <= value[0][1] < gy2}
        if point is not None and score >= COIN_THRESHOLD:
            self._coin_observed[(round(point[0]/16), round(point[1]/16))] = point, now
            return IconDetection(score, point, point)
        slots = list(settings.slots) if settings else []
        slots += [p for p, stamp in self._coin_observed.values() if now-stamp < 30]
        hit = partial_icon(image, template, region, slots)
        return hit or IconDetection(score, point, point)

    def save_coin_diagnostics(self, before, after, failed=False, continued=False):
        folder = BASE / 'diagnostics'
        folder.mkdir(exist_ok=True)
        stamp = (time.strftime('%Y%m%d_%H%M%S') + '_coin' if failed or not self.loop_enabled
                 else 'latest_coin')
        if continued:
            stamp = 'latest_coin_uncertain'
        images = [(folder/(stamp+'_before.png'), before), (folder/(stamp+'_after.png'), after)]
        writer = getattr(self, 'diagnostic_writer', None)
        if writer is not None and not failed:
            writer.submit_latest('coin', images)
        else:
            write_diagnostics(images)

    def get_purchase_policy(self):
        if not hasattr(self, 'purchase_policy'):
            self.purchase_policy = PurchasePolicy()
        return self.purchase_policy

    def update_purchase_policy(self, value, confidence=0.):
        policy = self.get_purchase_policy()
        previous = policy.mode
        policy.observe(value, confidence)
        if policy.mode != previous:
            self.say('资金策略：'+policy.caption.replace('\n', '；'))

    def read_balance(self, image, force=False):
        if not self.get_purchase_policy().enabled:
            # A numeric sentinel bypasses optional-purchase "unknown amount"
            # gates without publishing an invented balance to the dashboard.
            return 0
        # Failed OCR keeps the displayed amount but cannot authorize other purchases.
        if not hasattr(self, 'balance_reader'):
            self.get_purchase_policy().observe(None)
            return None
        now = time.monotonic()
        if not force and now-self.last_balance_read < 0.8:
            return None
        self.last_balance_read = now
        try:
            value, confidence = self.balance_reader.read(image, self.money_region)
            if value is None:
                self.balance_error = '未识别到完整数字，请重新框选余额区域。'
                self.update_purchase_policy(None)
                return None
            self.balance = value
            if self.balance_start is None:
                self.balance_start = value
            self.balance_seen = time.strftime('%H:%M:%S')
            self.balance_error = ''
            self.update_purchase_policy(value, confidence)
            logger.info('金币余额：value=%s confidence=%.4f delta=%+d', value, confidence, value-self.balance_start)
            return value
        except Exception as error:
            if self.balance_error != str(error):
                logger.warning('金币余额识别不可用：%s', error)
            self.balance_error = str(error)
            self.update_purchase_policy(None)
            return None

    def start_balance_task(self):
        if getattr(self, 'preview', False):
            return
        if self.busy:
            self.status.set('请先停止，等待当前操作结束。')
            return
        self.busy = True
        self.running.set()
        self.status.set('2秒后只读取金币余额，请切回游戏。')
        threading.Thread(target=self.run_balance_task, daemon=True).start()

    def run_balance_task(self):
        try:
            if not self.wait(2):
                return
            handle = self.get_game_target()
            self.active_handle = handle
            self.balance_start = None
            value = self.read_balance(capture(handle), force=True)
            self.say(f'当前金币余额：{value}。' if value is not None else '余额未读取：' + self.balance_error)
        except Exception as error:
            self.say(str(error))
        finally:
            self.running.clear()
            self.active_handle = None
            self.busy = False
            self.current_phase = 'idle'

    @measured_action('key')
    def press_key(self, handle, key, label):
        if not self.running.is_set():
            return False
        if not game_is_foreground(handle):
            raise RuntimeError('已暂停：游戏不在前台。')
        emulator = isinstance(handle, AdbEmulator)
        if emulator:
            if key != 0x58 or label != 'X' or not handle.settings.sell_key:
                raise RuntimeError('此模拟器操作需要已配置的售出键。装备请使用拖拽销毁。')
            key = ord(handle.settings.sell_key)
            label = f'模拟器售出键 {handle.settings.sell_key}'
        message_mode = not emulator and self.input_method == 'message'
        if message_mode:
            # MAA PC defaults to SendMessage keyboard input.
            window_message(handle, 0x0006, 1)  # WM_ACTIVATE / WA_ACTIVE
            if not self.wait_action(0.01):
                return False
            message_key(handle, key)
        else:
            keyboard_event(key)
        try:
            held = self.wait(.05) if emulator else self.wait_action(.05)
            if not held:
                return False
        finally:
            if message_mode:
                message_key(handle, key, up=True)
            else:
                keyboard_event(key, up=True)
        logger.info('%s按键已发送并释放：input=%s。', label, self.input_method)
        return self.running.is_set()

    def refresh(self, handle):
        if isinstance(handle, AdbEmulator):
            if handle.settings.refresh_point is None:
                raise RuntimeError('请先标记模拟器的刷新按钮。')
            return self.click(handle, handle.settings.refresh_point)
        return self.press_key(handle, 0x44, 'D')

    def park_cursor(self, handle):
        if not self.running.is_set():
            return False
        if not game_is_foreground(handle):
            raise RuntimeError('已暂停：游戏不在前台，未移动指针。')
        if isinstance(handle, AdbEmulator):
            return True
        x, y, w, h = geometry(handle)
        if not user32.SetCursorPos(x+round(20*w/SIZE[0]), y+round(20*h/SIZE[1])):
            raise RuntimeError('无法移开鼠标指针，已暂停。')
        return self.running.is_set()

    @measured_action('sale')
    def sell_after_purchase(self, handle, before, shop_point, delay, operator_name='目标干员'):
        sell_key = handle.settings.sell_key if isinstance(handle, AdbEmulator) else 'X'
        if not self.wait_action(max(0.85, delay)):
            return False
        if not self.park_cursor(handle):
            return False
        sx, sy = map(round, shop_point)
        card_region = (max(0, sx - 65), max(0, sy - 150), min(SIZE[0], sx + 65),
                       min(SIZE[1], sy + 25))
        trace = {'purchase': [], 'sale': []}
        candidate = None
        deadline = time.monotonic()+1.5
        for frame in range(12):
            bought = capture(handle)
            card_delta = patch_change(before, bought, card_region)
            evidence = candidate.evaluate(bought) if candidate else None
            trace['purchase'].append(dict(card_delta=card_delta, evidence=evidence))
            if card_delta >= 8 and evidence and evidence['present']:
                signature = candidate
                break
            candidate = UnitSignature.build(before, bought, self.sell_point) if card_delta >= 8 else None
            if frame == 11 or time.monotonic() >= deadline:
                self.save_trade_diagnostics(before, bought, failed=True, evidence=trace)
                raise RuntimeError(f'购买后未确认卡片及固定位置出现变化，已暂停，未点击卖出位置或按 {sell_key}。请检查卖出点位或入场动画。')
            if not self.wait(.06):
                return False
        self.read_balance(bought)
        logger.info('买入后多帧确认：卡片变化=%.3f 新增特征=%s 点位=%s', card_delta, len(signature.patches), self.sell_point)
        if not self.click(handle, self.sell_point):
            return False
        if not self.wait_action(0.25):
            return False
        if not self.press_key(handle, 0x58, 'X'):
            return False
        if not self.park_cursor(handle):
            return False
        if not self.wait_action(0.75):
            return False
        deadline = time.monotonic()+1.5
        gone_streak = 0
        sale_frames = []
        for frame in range(12):
            sold = capture(handle)
            sale_frames.append(sold)
            evidence = signature.evaluate(sold)
            trace['sale'].append(evidence)
            gone_streak = gone_streak+1 if evidence['gone'] else 0
            logger.info('X卖出多帧确认：frame=%s 特征消失=%s/%s 特征仍在=%s 连续确认=%s',
                        frame+1, evidence['gone_votes'], evidence['patches'], evidence['present_votes'], gone_streak)
            if gone_streak >= 2:
                break
            if frame == 11 or time.monotonic() >= deadline:
                break
            if not self.wait(.06):
                return False
        self.read_balance(sold, force=True)
        failed = gone_streak < 2
        self.save_trade_diagnostics(before, bought, sold, failed=failed, evidence=trace)
        if failed:
            self.say(f'已点击固定位置并按一次 {sell_key}，但多帧仍未确认干员离开，自动暂停。请查看 diagnostics 截图和特征记录。')
            return False
        self._coin_seed = (time.monotonic(), handle, sale_frames[-2:])
        if self.collect_enabled:
            self.say(f'已确认{operator_name}卖出，准备收取地面金币。')
        else:
            self.say(f'已购买{operator_name}，点击固定位置后按 {sell_key} 卖出；已确认干员离开，自动暂停。')
        return True

    def save_trade_diagnostics(self, before, bought, sold=None, failed=False, evidence=None):
        folder = BASE / 'diagnostics'
        folder.mkdir(exist_ok=True)
        stamp = (time.strftime('%Y%m%d_%H%M%S') + '_trade' if failed or not self.loop_enabled
                 else 'latest_trade')
        images = [(folder/(stamp+'_'+label+'.png'), frame)
                  for label, frame in (('before', before), ('bought', bought), ('sold', sold)) if frame is not None]
        metadata = (folder/(stamp+'_evidence.json'), evidence) if evidence is not None else None
        writer = getattr(self, 'diagnostic_writer', None)
        if writer is not None and not failed:
            writer.submit_latest('trade', images, metadata)
        else:
            write_diagnostics(images, metadata)

    def record_shop_uncertainty(self, decision, threshold):
        folder = BASE/'diagnostics'
        folder.mkdir(exist_ok=True)
        decision.image.crop(SHOP_REGION).save(folder/'latest_shop_uncertain.png')
        (folder/'latest_shop_uncertain.json').write_text(json.dumps({
            'threshold': threshold, 'frames': decision.trace, 'samples': decision.samples,
            'time': time.strftime('%Y-%m-%d %H:%M:%S')}, ensure_ascii=False, indent=2), encoding='utf-8')

    def report_performance(self, report):
        try:
            folder = BASE/'diagnostics'
            folder.mkdir(exist_ok=True)
            report['completed_cycles'] = self.stats['cycles']
            report['refreshes'] = self.stats['refreshes']
            report['timings'] = getattr(self, 'timing', TimingSettings()).dump()
            report['recommended_candidate'] = recommend_timing(report, len(self.active_targets)).dump()
            report['recommendation_margin'] = .10
            report['recommendation_game_limit_calibrated'] = False
            (folder/'latest_performance.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        except OSError:
            logger.exception('性能记录保存失败')
        labels = {'capture': '截图', 'name_match': '姓名检索', 'balance_ocr': '余额OCR',
                  'coin_match': '金币检索', 'free_match': 'FREE', 'image_check': '画面复核',
                  'sale_check': '买卖特征复核', 'input_send': '输入发送', 'wait': '主动等待'}
        parts = [f'{labels.get(key, key)}{value["total_ms"]:.0f}ms' for key, value in report['stages'].items()]
        text = f'性能汇总：总计{report["elapsed_ms"]/1000:.2f}秒；'+ '，'.join(parts)+f'，其他{report["other_ms"]:.0f}ms。'
        logger.info(text)
        if getattr(self, 'ui', None):
            self.root.after(0, lambda: self.ui.append_log(text))

    def run(self, delay, threshold, limit):
        refreshes = cycles = collected = 0
        uncertain_rounds = 0
        profiling = False
        self.stats = {'cycles': 0, 'refreshes': 0, 'coins': 0}
        self.balance_start = None
        self._shop_snapshot = self._coin_seed = None
        self.current_phase = 'starting'
        self._minute_loop_active = True
        try:
            if not self.wait(2):
                return
            if getattr(self, 'performance_enabled', False):
                PERFORMANCE.start()
                profiling = True
            handle = self.get_game_target()
            self.active_handle = handle
            while self.running.is_set():
                self.poll_minute_calibration()
                if self.prepare_items(handle) is None:
                    return
                self.current_phase = 'search'
                image = self.next_shop_frame(handle)
                self.read_balance(image)
                decision = scan_shop(image, self.find_operator, lambda: capture(handle), self.wait,
                                     self.running.is_set, threshold)
                if decision.state == 'stopped':
                    return
                if decision.state == 'uncertain':
                    uncertain_rounds += 1
                    self.record_shop_uncertainty(decision, threshold)
                    if uncertain_rounds >= 3:
                        self.say('商店已复检3轮仍无法确认目标，未点击或刷新。请检查 diagnostics/latest_shop_uncertain.png 并重新框选姓名模板。')
                        return
                    self.say(f'姓名暂未稳定，保留当前商店自动复检（{uncertain_rounds}/3）。')
                    continue
                uncertain_rounds = 0
                image = decision.image
                if decision.state == 'target':
                    target, again, point2 = decision.target, decision.score, decision.point
                    self.current_target_name = target.name
                    confirm = image
                    if not self.get_purchase_policy().is_recovery_target(target):
                        # Refresh the amount from this exact confirmation frame, before clicking.
                        amount = self.read_balance(confirm, force=True)
                        if amount is None or not self.get_purchase_policy().allows(target):
                            self.say(f'资金保护：本次跳过{target.name}，继续检索补金币目标或按设置刷新。')
                            continue
                    self.current_phase = 'buy'
                    if getattr(self, 'minute_calibration', None):
                        self.minute_calibration.begin_trade()
                    if not self.click(handle, (point2[0], point2[1] - 105), count=2):
                        return
                    if not self.sell_enabled:
                        self.say(f'已双击{target.name}卡片（匹配度{again:.3f}），自动暂停。请确认买入结果。')
                        return
                    key = handle.settings.sell_key if isinstance(handle, AdbEmulator) else 'X'
                    self.say(f'已点击{target.name}卡片（匹配度{again:.3f}），准备选中干员并按 {key} 卖出。')
                    self.current_phase = 'sell'
                    if not self.sell_after_purchase(handle, confirm, point2, delay, operator_name=target.name):
                        return
                    if self.prepare_items(handle) is None:
                        return
                    if not self.collect_enabled:
                        return
                    self.current_phase = 'collect'
                    count = self.collect_coins(handle)
                    if count is None:
                        return
                    cycles += 1
                    if getattr(self, 'minute_calibration', None):
                        self.minute_calibration.cycle_completed(count)
                    collected += count
                    self.stats = {'cycles': cycles, 'refreshes': refreshes, 'coins': collected}
                    if not self.loop_enabled:
                        self.say(f'本轮买卖完成，已确认{count}处金币图标消失，自动暂停。')
                        return
                    skipped = '（本轮跳过未确认金币）' if getattr(self, 'coin_step_skipped', False) else ''
                    self.say(f'闭环完成{cycles}轮{skipped}，累计收取{collected}处金币、刷新{refreshes}次；继续下一轮。')
                    self.current_phase = 'waiting'
                    continue
                controller = getattr(self, 'item_automation', None)
                candidate = controller.find_purchase(image, threshold) if controller else None
                if candidate:
                    item_result = controller.buy_and_use(handle, candidate, delay, threshold)
                    if not item_result:
                        return
                    if item_result == 'skipped':
                        continue
                    if not self.loop_enabled:
                        self.say('消耗品已购买并确认使用，自动暂停。')
                        return
                    continue
                if refreshes >= limit:
                    self.say(f'达到本轮上限：已刷新{refreshes}次，自动停止。')
                    return
                checked = self.ensure_free(handle, image)
                if checked is None:
                    return
                if checked is not image:
                    # Recovered FREE must not hide a target that appeared during the wait.
                    _, new_score, _ = self.find_operator(checked, threshold)
                    if new_score >= threshold or (controller and controller.find_purchase(checked, threshold)):
                        continue
                image = checked
                if not self.refresh(handle):
                    return
                self.current_phase = 'refresh'
                self.refresh_attempts = 1
                try:
                    verified = self.verify_refresh(handle, image, delay,
                                                   max_attempts=min(3, limit-refreshes), search_threshold=threshold)
                finally:
                    refreshes += self.refresh_attempts
                    self.stats = {'cycles': cycles, 'refreshes': refreshes, 'coins': collected}
                if not verified:
                    return
                if verified == 'rescan':
                    self.say(f'保留疑似目标并返回复核，累计刷新{refreshes}次。')
                else:
                    self.say(f'已确认商店变化，刷新{refreshes}次；继续检索已启用的目标。')
        except Exception as error:
            logger.exception('自动模式停止')
            self.say(str(error))
        finally:
            self._minute_loop_active = False
            session = getattr(self, 'minute_calibration', None)
            if session is not None:
                report = session.interrupt()
                PERFORMANCE.set_observer(None)
                if report is not None:
                    self.publish_calibration(report)
            self.running.clear()
            self.active_handle = None
            self.busy = False
            self.current_phase = 'idle'
            logger.info('本次自动模式结束：闭环=%s轮 刷新=%s次 金币=%s处', cycles, refreshes, collected)
            if profiling:
                report = PERFORMANCE.finish()
                if report:
                    self.report_performance(report)


if __name__ == '__main__':
    if '--self-test' in sys.argv:
        from release_checks import run
        report = sys.argv[sys.argv.index('--report')+1] if '--report' in sys.argv else None
        raise SystemExit(run(report))
    logging.basicConfig(filename=BASE / 'helper.log', level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(message)s', encoding='utf-8')
    if '--preview' in sys.argv:
        Helper(preview=True).root.mainloop()
        raise SystemExit(0)
    # Direct launches must follow the same privilege path as start.cmd.
    from bootstrap import is_administrator, launch_elevated
    if not is_administrator():
        logger.warning('当前助手不是管理员，转交启动器申请与游戏一致的权限。')
        try:
            launch_elevated()
        except RuntimeError as error:
            logger.error(str(error))
            tk.Tk().withdraw()
            messagebox.showerror('需要管理员权限', 'Windows 未批准管理员启动。请重新打开 start.cmd，允许系统权限提示。')
            raise SystemExit(1)
        raise SystemExit(0)
    logger.info('管理员权限：YES')
    Helper().root.mainloop()
