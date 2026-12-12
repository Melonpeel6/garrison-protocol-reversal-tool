"""Offline checks for the actual frozen executable. Never sends game input."""
import json
from pathlib import Path
import sys
import traceback

from app_paths import APP_NAME, APP_VERSION, data_dir, resource_path


def run(report_path=None):
    report = {'app': APP_NAME, 'version': APP_VERSION, 'frozen': bool(getattr(sys, 'frozen', False))}
    try:
        import cv2
        import numpy as np
        from PIL import Image, ImageTk
        import tkinter as tk
        from money_reader import MoneyReader
        from helper_ui import HelperUI
        report['opencv'] = cv2.__version__
        report['numpy'] = np.__version__
        root = tk.Tk()
        root.withdraw()
        photo = ImageTk.PhotoImage(Image.new('RGB', (12, 12), 'white'), master=root)
        root.update_idletasks()
        root.destroy()
        report['tkinter'] = 'OK'
        from emulator_controller import EmulatorSettings, select_serial
        if select_serial('usb-phone\tdevice\nemulator-5554\tdevice') != 'emulator-5554':
            raise RuntimeError('Emulator selection self-test failed')
        example = EmulatorSettings.load({'enabled': True, 'title': 'Emulator', 'refresh_point': [1500, 625]}, (1680, 1004))
        if not example.enabled or example.refresh_point != (1500, 625):
            raise RuntimeError('Emulator profile self-test failed')
        report['emulator'] = {'offline_target_selection': True, 'real_device_used': False}
        from runtime_timing import TimingSettings
        fastest = TimingSettings(.01, .01, .01)
        if abs(fastest.action_delay(.5)-.005) > 1e-10 or TimingSettings.load(fastest.dump()) != fastest:
            raise RuntimeError('Timing controls self-test failed')
        try:
            TimingSettings(drag_duration=0)
        except ValueError:
            pass
        else:
            raise RuntimeError('Zero drag duration must be rejected')
        report['timing_controls'] = {'minimum_refresh_seconds': .01, 'minimum_drag_seconds': .01,
                                    'minimum_action_wait_multiplier': .01, 'saved_roundtrip': True}
        from shop_recognition import scan_shop
        from types import SimpleNamespace
        target = SimpleNamespace(key='offline_wu', name='乌有')
        hits = iter([(target, .935, (400, 950)), (target, .89, (400, 950)), (target, .97, (402, 950))])
        still = Image.new('RGB', (1680, 1004), 'gray')
        decision = scan_shop(still, lambda *_: next(hits), lambda: still, lambda _: True, lambda: True, .93)
        if decision.state != 'target' or decision.samples != 3:
            raise RuntimeError('Temporal shop recognition recovery failed')
        from performance_stats import PerformanceStats
        performance = PerformanceStats()
        performance.start()
        performance.measure('offline')(lambda: None)()
        if performance.finish()['stages']['offline']['count'] != 1:
            raise RuntimeError('Performance collector failed')
        report['temporal_shop_recognition'] = {'flicker_recovered': True, 'performance_collector': True}
        from sale_verification import UnitSignature
        empty = Image.new('RGB', (140, 180), (180, 170, 150))
        occupied = empty.copy()
        occupied.paste((20, 60, 30), (20, 25, 65, 75))
        departed = empty.copy()
        departed.paste((255, 255, 255), (90, 155, 115, 180))
        signature = UnitSignature.build(empty, occupied, (90, 155))
        if not signature.evaluate(occupied)['present'] or signature.evaluate(occupied)['gone'] or not signature.evaluate(departed)['gone']:
            raise RuntimeError('Sale appearance/cursor self-test failed')
        report['sale_confirmation'] = {'unit_features': True, 'cursor_ignored': True, 'still_present_rejected': True}
        from runtime_timing import recommend_timing
        if recommend_timing().dump() != dict(refresh_delay=.10, drag_duration=.11, action_wait_multiplier=.55):
            raise RuntimeError('Candidate speed settings failed')
        from diagnostic_writer import DiagnosticWriter
        import tempfile
        with tempfile.TemporaryDirectory(prefix='garrison_diagnostic_check_') as directory:
            folder = Path(directory)
            assert folder.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
            writer = DiagnosticWriter(folder)
            writer.submit_latest('trade', [(folder/'check.png', empty)])
            if not writer.flush(5) or Image.open(folder/'check.png').size != empty.size:
                raise RuntimeError('Background diagnostics self-test failed')
        report['tail_optimization'] = {'background_png': True, 'recommended_candidate': recommend_timing().dump(),
                                     'game_limit_calibrated': False}
        from minute_calibration import MinuteCalibration
        now = [0.]
        minute = MinuteCalibration(lambda: now[0], 'offline-device')
        minute.start(TimingSettings())
        for n in range(20):
            minute.record_stage('capture', n, n+.07)
            minute.record_stage('name_match', n+.07, n+.073)
        now[0] = 60.
        minute_result = minute.finish_if_due()
        if not minute_result['complete'] or minute_result['measured_seconds'] != 60:
            raise RuntimeError('Minute calibration failed')
        report['minute_calibration'] = {'window_seconds': 60, 'verified': True}
        from free_marker import find_free, FREE_THRESHOLD, calibrate_free_region
        free_image = Image.open(resource_path('resources/free_default.png')).convert('RGB')
        region = (0, 0, free_image.width, free_image.height)
        free_score, _ = find_free(free_image, region=region)
        empty_score, _ = find_free(Image.new('RGB', free_image.size, (20, 20, 20)), region=region)
        if free_score < .99 or empty_score >= FREE_THRESHOLD:
            raise RuntimeError(f'FREE self-test mismatch: {free_score}, {empty_score}')
        report['free_marker'] = {'present_score': free_score, 'absent_score': empty_score}
        shifted = Image.new('RGB', (1680, 1004), (30, 30, 30))
        shifted.paste(free_image, (1280, 675))
        shifted_region = calibrate_free_region(shifted, (1250, 650, 1510, 755))
        if find_free(shifted)[0] >= FREE_THRESHOLD or find_free(shifted, region=shifted_region)[0] < FREE_THRESHOLD:
            raise RuntimeError('Shifted FREE calibration failed')
        report['free_marker']['shifted_calibration'] = True
        from purchase_policy import PurchasePolicy
        from types import SimpleNamespace
        policy = PurchasePolicy()
        if not PurchasePolicy(enabled=False).allows(SimpleNamespace(is_wuyou=False)):
            raise RuntimeError('Disabled OCR must bypass optional funds guard')
        optional = SimpleNamespace(is_wuyou=False)
        wuyou = SimpleNamespace(is_wuyou=True)
        for amount, allowed in [(19, False), (20, False), (39, False), (40, True), (25, True)]:
            policy.observe(amount, .99)
            if policy.allows(optional) != allowed or not policy.allows(wuyou):
                raise RuntimeError(f'Funds protection self-test failed at {amount}')
        policy.observe(None)
        if policy.allows(optional) or not policy.allows(wuyou):
            raise RuntimeError('Unknown balance must only allow Wuyou')
        report['funds_guard'] = {'restrict_below': 20, 'resume_at': 40, 'verified': True}
        policy.set_thresholds(30, 60)
        policy.observe(29, .99)
        if policy.allows(optional):
            raise RuntimeError('Custom funds lower limit failed')
        policy.observe(60, .99)
        if not policy.allows(optional):
            raise RuntimeError('Custom funds resume limit failed')
        try:
            policy.set_thresholds(20, 100)
        except ValueError:
            pass
        else:
            raise RuntimeError('Funds limit must not exceed 99')
        report['funds_guard']['custom_limits'] = True
        report['funds_guard']['maximum_limit'] = 99
        from operator_targets import TargetLibrary
        import tempfile
        with tempfile.TemporaryDirectory(prefix='garrison_exe_check_') as folder:
            target = Path(folder).resolve()
            assert target.is_relative_to(Path(tempfile.gettempdir()).resolve())
            library = TargetLibrary(target, preset_path=resource_path('resources/preset_templates'))
            if library.load_error or len(library.targets) != 10 or [t.name for t in library.enabled()] != ['乌有']:
                raise RuntimeError('Bundled preset initialization failed: '+library.load_error)
        report['preset_templates'] = {'operators': 10, 'default_enabled': ['乌有'], 'initialized': True}
        from inventory_vision import locate_icon
        from item_targets import ItemLibrary
        coin = np.asarray(Image.open(resource_path('resources/coin_default.png')).convert('L'))
        ch, cw = coin.shape
        scene = Image.new('RGB', (180, 140), (90, 90, 90))
        scene.paste(Image.fromarray(coin).convert('RGB'), (60, 40))
        center = (60+cw/2, 40+ch/2)
        scene.paste((35, 45, 70), (60+cw//2, 40, 60+cw, 40+ch))
        hit = locate_icon(scene, coin, (0, 0, 180, 140), [center])
        if not hit.partial or hit.score < .94 or hit.grab[0] >= center[0]:
            raise RuntimeError('Partial occlusion localization failed')
        with tempfile.TemporaryDirectory(prefix='garrison_item_check_') as folder:
            target = Path(folder).resolve()
            assert target.is_relative_to(Path(tempfile.gettempdir()).resolve())
            items = ItemLibrary(target, preset_path=resource_path('resources/preset_templates'))
            if [t.name for t in items.targets] != ['见钱眼开玩偶', '炎国短刀'] or not items.targets[0].can_buy or items.targets[1].can_buy:
                raise RuntimeError('Bundled item preset initialization failed')
            item = items.add('离线装备检查', 'equipment')
            items.replace(item.key, 'icon', coin)
            loaded = next(t for t in ItemLibrary(target).targets if t.key == item.key)
            if loaded.can_buy or loaded.icon_template is None:
                raise RuntimeError('Equipment cleanup rule must never buy')
        report['items'] = {'preset_rules': 2, 'equipment_buy_blocked': True, 'partial_localization': True, 'visible_grab': True}
        image = Image.open(resource_path('resources/ocr_sample.png')).convert('RGB')
        import requests
        original_request = requests.sessions.Session.request
        def no_network(*args, **kwargs):
            raise RuntimeError('Offline self-test attempted network access')
        requests.sessions.Session.request = no_network
        try:
            value, confidence = MoneyReader().read(image, (0, 0, image.width, image.height))
        finally:
            requests.sessions.Session.request = original_request
        if value != 74 or confidence < .9:
            raise RuntimeError(f'OCR sample mismatch: {value}, {confidence}')
        report['offline_ocr'] = {'value': value, 'confidence': confidence}
        report['network_disabled_during_ocr'] = True
        report['data_dir'] = str(data_dir())
        report['game_input_sent'] = False
        report['ok'] = True
    except Exception:
        report['ok'] = False
        report['error'] = traceback.format_exc()
    output = Path(report_path) if report_path else data_dir()/'selftest.json'
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if report['ok'] else 1
