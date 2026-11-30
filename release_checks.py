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
        from free_marker import find_free, FREE_THRESHOLD
        free_image = Image.open(resource_path('resources/free_default.png')).convert('RGB')
        region = (0, 0, free_image.width, free_image.height)
        free_score, _ = find_free(free_image, region=region)
        empty_score, _ = find_free(Image.new('RGB', free_image.size, (20, 20, 20)), region=region)
        if free_score < .99 or empty_score >= FREE_THRESHOLD:
            raise RuntimeError(f'FREE self-test mismatch: {free_score}, {empty_score}')
        report['free_marker'] = {'present_score': free_score, 'absent_score': empty_score}
        from purchase_policy import PurchasePolicy
        from types import SimpleNamespace
        policy = PurchasePolicy()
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
