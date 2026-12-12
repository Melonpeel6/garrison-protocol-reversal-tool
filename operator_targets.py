"""User-defined name-image targets, with non-destructive template replacement."""
from dataclasses import dataclass, field
import json
from pathlib import Path
import uuid

import cv2
import numpy as np


@dataclass
class OperatorTarget:
    key: str
    name: str
    filename: str
    enabled: bool = True
    template: object = field(default=None, repr=False)
    name_anchor_y: int | None = None

    @property
    def is_wuyou(self):
        return self.key == 'legacy_wuyou' or self.name.strip() in ('乌有', '烏有')

    @property
    def replenishes_funds(self):
        return self.is_wuyou or self.name.strip() in ('诗怀雅', '詩懷雅', '琳琅诗怀雅', '琳琅詩懷雅')


class TargetLibrary:
    def __init__(self, base, preset_path=None):
        self.base = Path(base)
        self.path = self.base / 'operator_targets.json'
        self.targets = []
        self.load_error = ''
        if not self.path.exists():
            if (self.base / 'wuyou.png').exists():
                self.targets = [OperatorTarget('legacy_wuyou', '乌有', 'wuyou.png')]
            elif preset_path is not None:
                try:
                    self._install_presets(preset_path)
                except (OSError, ValueError, cv2.error) as error:
                    self.targets = []
                    self.load_error = f'预置模板载入失败：{error}'
        else:
            try:
                data = json.loads(self.path.read_text(encoding='utf-8'))
                if not isinstance(data, dict) or not isinstance(data.get('targets'), list):
                    raise ValueError('目标列表格式不正确')
                keys = set()
                for item in data['targets']:
                    key, name, filename = item['id'], item['name'], item['template']
                    if not isinstance(key, str) or not key or key in keys:
                        raise ValueError('目标编号重复或无效')
                    if not isinstance(name, str) or not name.strip():
                        raise ValueError('目标名称为空')
                    if not isinstance(filename, str):
                        raise ValueError('模板路径无效')
                    relative = Path(filename)
                    if filename != 'wuyou.png' and not (
                            not relative.is_absolute() and len(relative.parts) == 2 and
                            relative.parts[0] == 'operator_templates' and relative.suffix.lower() == '.png'):
                        raise ValueError('模板必须位于 operator_templates 目录')
                    if not (self.base / relative).resolve().is_relative_to(self.base.resolve()):
                        raise ValueError('模板路径超出程序目录')
                    anchor = item.get('name_anchor_y')
                    self.targets.append(OperatorTarget(key, name.strip(), filename,
                        bool(item.get('enabled', True)), name_anchor_y=anchor if type(anchor) is int else None))
                    keys.add(key)
            except (OSError, ValueError, TypeError, KeyError) as error:
                self.targets = []
                self.load_error = f'目标列表读取失败：{error}'
        for target in self.targets:
            try:
                target.template = cv2.imdecode(np.fromfile(self.base / target.filename, dtype=np.uint8), 0)
                if target.template is not None and (target.template.ndim != 2 or
                                                    float(target.template.std()) < 12):
                    target.template = None
                if target.template is None or (target.name_anchor_y is not None and
                        not 0 <= target.name_anchor_y < target.template.shape[0]):
                    target.name_anchor_y = None
            except (OSError, ValueError, cv2.error):
                target.template = None

    def _install_presets(self, folder):
        folder = Path(folder)
        if not (folder/'operator_targets.json').exists():
            return
        starter = TargetLibrary(folder)
        if starter.load_error or not starter.targets or any(t.template is None for t in starter.targets):
            raise ValueError(starter.load_error or '预置模板不完整')
        prepared = []
        for target in starter.targets:
            filename = self._write_template(target.template)
            prepared.append(OperatorTarget(target.key, target.name, filename,
                                           target.enabled, target.template.copy(), target.name_anchor_y))
        self.targets = prepared
        self.save()

    def save(self):
        data = {'version': 1, 'targets': [
            {'id': t.key, 'name': t.name, 'template': t.filename, 'enabled': t.enabled,
             **({'name_anchor_y': t.name_anchor_y} if t.name_anchor_y is not None else {})}
            for t in self.targets]}
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(self.path)

    def _write_template(self, template):
        if template.ndim != 2 or not (15 <= template.shape[1] <= 300 and 12 <= template.shape[0] <= 80):
            raise ValueError('请框选姓名及上方少量文字，宽15～300、高12～80像素。')
        if float(template.std()) < 12:
            raise ValueError('框选区域缺少姓名细节。')
        folder = self.base / 'operator_templates'
        folder.mkdir(exist_ok=True)
        filename = f'operator_templates/{uuid.uuid4().hex}.png'
        success, encoded = cv2.imencode('.png', template)
        if not success:
            raise ValueError('无法保存姓名模板。')
        encoded.tofile(self.base / filename)
        return filename

    def add(self, name, template, name_anchor_y=None):
        name = name.strip()
        if not name or len(name) > 40:
            raise ValueError('请输入1～40个字的目标名称，用来区分模板。')
        if any(t.name == name for t in self.targets):
            raise ValueError('名称已存在，请选中该行重新框选，或换一个名称。')
        filename = self._write_template(template)
        target = OperatorTarget(uuid.uuid4().hex, name, filename, True, template.copy(), name_anchor_y)
        self.targets.append(target)
        self.save()
        return target

    def replace(self, key, template, name_anchor_y=None):
        target = next(t for t in self.targets if t.key == key)
        filename = self._write_template(template)
        target.filename = filename
        target.template = template.copy()
        target.name_anchor_y = name_anchor_y
        self.save()
        return target

    def remove(self, key):
        # Keep the image file: removing a list entry must not delete user assets.
        self.targets = [t for t in self.targets if t.key != key]
        self.save()

    def enabled(self):
        return [t for t in self.targets if t.enabled]
