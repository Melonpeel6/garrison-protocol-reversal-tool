"""Separate shop/inventory templates and explicit consumable/equipment rules."""
from dataclasses import dataclass, field
import json
from pathlib import Path
import uuid
import shutil

import cv2
import numpy as np


@dataclass
class ItemTarget:
    key: str
    name: str
    kind: str
    enabled: bool = True
    buy_enabled: bool = True
    shop_filename: str | None = None
    icon_filename: str | None = None
    shop_template: object = field(default=None, repr=False)
    icon_template: object = field(default=None, repr=False)

    @property
    def is_wuyou(self):
        return False

    @property
    def can_buy(self):
        return self.enabled and self.kind == 'consumable' and self.buy_enabled and self.shop_template is not None


class ItemLibrary:
    def __init__(self, base, preset_path=None):
        self.base = Path(base)
        self.path = self.base/'item_targets.json'
        self.targets = []
        self.load_error = ''
        if not self.path.exists():
            if preset_path is not None:
                try:
                    self._install_presets(preset_path)
                except (OSError, ValueError, cv2.error) as error:
                    self.targets = []
                    self.load_error = f'预置道具载入失败：{error}'
            return
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            keys = set()
            for entry in data['targets']:
                if not isinstance(entry['id'], str) or not entry['id'] or entry['id'] in keys or not entry['name'].strip() or entry['kind'] not in ('consumable', 'equipment'):
                    raise ValueError('道具名称、编号或类型无效')
                keys.add(entry['id'])
                target = ItemTarget(entry['id'], entry['name'].strip(), entry['kind'],
                                    bool(entry.get('enabled', True)), bool(entry.get('buy', True)))
                for role in ('shop', 'icon'):
                    filename = entry.get(role)
                    if filename:
                        path = self._path(filename)
                        setattr(target, role+'_filename', filename)
                        if path.is_file():
                            template = cv2.imdecode(np.fromfile(path, dtype=np.uint8), 0)
                            if template is not None and float(template.std()) >= 12:
                                setattr(target, role+'_template', template)
                if target.kind == 'equipment':
                    target.buy_enabled = False
                self.targets.append(target)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, cv2.error) as error:
            self.targets = []
            self.load_error = f'道具规则读取失败：{error}'

    def _install_presets(self, folder):
        folder = Path(folder)
        if not (folder/'item_targets.json').exists():
            return
        source = ItemLibrary(folder)
        if source.load_error or not source.targets or any(t.icon_template is None or (
                t.kind == 'consumable' and t.buy_enabled and t.shop_template is None) for t in source.targets):
            raise ValueError(source.load_error or '预置道具模板不完整')
        (self.base/'item_templates').mkdir(exist_ok=True)
        prepared = []
        for item in source.targets:
            target = ItemTarget(item.key, item.name, item.kind, item.enabled, item.buy_enabled)
            for role in ('shop', 'icon'):
                filename = getattr(item, role+'_filename')
                if filename:
                    destination = 'item_templates/'+uuid.uuid4().hex+'.png'
                    shutil.copy2(source._path(filename), self._path(destination))
                    setattr(target, role+'_filename', destination)
                    setattr(target, role+'_template', getattr(item, role+'_template').copy())
            prepared.append(target)
        self.targets = prepared
        self.save()

    def _path(self, filename):
        path = Path(filename)
        if path.is_absolute() or len(path.parts) != 2 or path.parts[0] != 'item_templates' or path.suffix.lower() != '.png':
            raise ValueError('道具模板必须位于 item_templates 目录')
        full = (self.base/path).resolve()
        if not full.is_relative_to(self.base.resolve()):
            raise ValueError('模板路径超出程序目录')
        return full

    def save(self):
        data = {'version': 1, 'targets': [
            {'id': t.key, 'name': t.name, 'kind': t.kind, 'enabled': t.enabled,
             'buy': t.buy_enabled if t.kind == 'consumable' else False,
             'shop': t.shop_filename, 'icon': t.icon_filename} for t in self.targets]}
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(self.path)

    def add(self, name, kind):
        name = name.strip()
        if not name or len(name) > 40 or any(t.name == name for t in self.targets):
            raise ValueError('道具名称需为1～40字且不能重复')
        if kind not in ('consumable', 'equipment'):
            raise ValueError('请选择道具类型')
        target = ItemTarget(uuid.uuid4().hex, name, kind, buy_enabled=kind == 'consumable')
        self.targets.append(target)
        self.save()
        return target

    def replace(self, key, role, template):
        if role not in ('shop', 'icon') or template.ndim != 2 or not (12 <= template.shape[0] <= 160 and 15 <= template.shape[1] <= 300) or float(template.std()) < 12:
            raise ValueError('请紧贴道具名称或图标框选，避免大块背景')
        target = next(t for t in self.targets if t.key == key)
        folder = self.base/'item_templates'
        folder.mkdir(exist_ok=True)
        filename = 'item_templates/'+uuid.uuid4().hex+'.png'
        cv2.imencode('.png', template)[1].tofile(self._path(filename))
        setattr(target, role+'_filename', filename)
        setattr(target, role+'_template', template.copy())
        self.save()

    def remove(self, key):
        self.targets = [t for t in self.targets if t.key != key]
        self.save()  # Images intentionally stay on disk.

    def enabled(self):
        return [t for t in self.targets if t.enabled]
