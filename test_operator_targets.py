import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np
from PIL import Image

from operator_targets import OperatorTarget, TargetLibrary
import wuyou_helper as app


class TargetLibraryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='guard_targets_')
        self.base = Path(self.temporary.name).resolve()
        assert self.base.is_relative_to(Path(tempfile.gettempdir()).resolve())
        self.addCleanup(self.temporary.cleanup)
        self.pattern = np.random.default_rng(7).integers(0, 255, (24, 52), dtype=np.uint8)

    def test_existing_wuyou_migrates_without_modifying_image(self):
        path = self.base/'wuyou.png'
        cv2.imencode('.png', self.pattern)[1].tofile(path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        library = TargetLibrary(self.base)
        self.assertEqual([t.name for t in library.enabled()], ['乌有'])
        library.save()
        reloaded = TargetLibrary(self.base)
        self.assertEqual(reloaded.targets[0].key, 'legacy_wuyou')
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)

    def test_arbitrary_multiple_targets_and_enabled_state_persist(self):
        library = TargetLibrary(self.base)
        a = library.add('自定义干员甲', self.pattern)
        b = library.add('任意别名/皮肤变体', self.pattern)
        library.add('示例目标丙', self.pattern)
        b.enabled = False
        library.save()
        loaded = TargetLibrary(self.base)
        self.assertEqual([t.name for t in loaded.enabled()], ['自定义干员甲', '示例目标丙'])
        self.assertTrue((self.base/a.filename).exists())
        self.assertNotIn('别名', a.filename)

    def test_replacing_or_removing_target_keeps_prior_image_files(self):
        library = TargetLibrary(self.base)
        a = library.add('目标甲', self.pattern)
        prior = self.base/a.filename
        old_bytes = prior.read_bytes()
        library.replace(a.key, 255-self.pattern)
        current = self.base/a.filename
        self.assertNotEqual(prior, current)
        self.assertEqual(prior.read_bytes(), old_bytes)
        library.remove(a.key)
        self.assertTrue(current.exists())
        self.assertEqual(TargetLibrary(self.base).targets, [])

    def test_duplicate_names_rejected(self):
        library = TargetLibrary(self.base)
        library.add('目标甲', self.pattern)
        with self.assertRaisesRegex(ValueError, '名称已存在'):
            library.add('目标甲', self.pattern)

    def test_corrupt_manifest_fails_closed_without_reenabling_legacy_target(self):
        (self.base/'operator_targets.json').write_text('{bad json', encoding='utf-8')
        cv2.imencode('.png', self.pattern)[1].tofile(self.base/'wuyou.png')
        library = TargetLibrary(self.base)
        self.assertEqual(library.targets, [])
        self.assertTrue(library.load_error)

    def test_outside_template_path_is_rejected(self):
        manifest = {'targets': [{'id': 'bad', 'name': 'bad', 'template': '../elsewhere.png'}]}
        (self.base/'operator_targets.json').write_text(json.dumps(manifest), encoding='utf-8')
        library = TargetLibrary(self.base)
        self.assertEqual(library.targets, [])
        self.assertTrue(library.load_error)

    def test_missing_target_image_stays_visible_as_invalid(self):
        library = TargetLibrary(self.base)
        target = library.add('目标甲', self.pattern)
        # Change only this isolated test manifest; do not delete any image.
        target.filename = 'operator_templates/missing.png'
        library.save()
        reloaded = TargetLibrary(self.base)
        self.assertEqual(reloaded.targets[0].name, '目标甲')
        self.assertIsNone(reloaded.targets[0].template)


class MultipleOperatorFlowTests(unittest.TestCase):
    def test_same_shop_processes_both_targets_before_refresh_without_coin_drops(self):
        h = app.Helper.__new__(app.Helper)
        h.running = threading.Event()
        h.running.set()
        h.busy = True
        h.active_handle = None
        h.sell_enabled = h.collect_enabled = h.loop_enabled = True
        free = object()
        a = OperatorTarget('a', '任意干员甲', 'a', template=np.zeros((20, 40), dtype=np.uint8))
        b = OperatorTarget('b', '任意干员乙', 'b', template=np.ones((20, 40), dtype=np.uint8))
        h.active_targets = [a, b]
        h.templates = {'free': free}
        h.wait = Mock(return_value=True)
        h.say = Mock()
        actions = []
        h.click = Mock(side_effect=lambda handle, point, **kwargs: actions.append(('buy', point)) or True)
        h.sell_after_purchase = Mock(side_effect=lambda *_a, **kwargs: actions.append(('sell', kwargs['operator_name'])) or True)
        h.collect_coins = Mock(side_effect=lambda *_: actions.append(('coins', 0)) or 0)
        h.balance_reader = Mock(read=Mock(return_value=(100, .99)))
        h.money_region = (0, 0, 1, 1)
        h.last_balance_read = 0.
        h.balance_start = None
        h.balance_error = ''

        def refresh(*_):
            actions.append(('D',))
            h.running.clear()
            return False

        h.refresh = Mock(side_effect=refresh)
        frames = ['both', 'both', 'only_b', 'only_b', 'empty', 'empty', 'empty']

        def match(frame, template, region):
            if template is free:
                return .99, (1500, 620)
            if frame == 'both':
                return (.97, (400, 950)) if template is a.template else (.99, (800, 950))
            if frame == 'confirm_a':
                self.assertIs(template, a.template)
                self.assertLess(region[2], 500)
                return .98, (400, 950)
            if frame == 'only_b':
                return (.2, (400, 950)) if template is a.template else (.98, (800, 950))
            if frame == 'confirm_b':
                self.assertIs(template, b.template)
                return .98, (800, 950)
            return .2, (400, 950)

        with patch.object(app, 'game_window', return_value=42), \
                patch.object(app, 'capture', side_effect=frames), \
                patch.object(app, 'find', side_effect=match), \
                patch('shop_recognition.name_motion', return_value=0.), \
                patch.object(app, 'find_free', return_value=(.99, (1550, 630))), \
                patch.object(app.logger, 'exception') as error:
            h.run(.85, .93, 200)
        error.assert_not_called()
        self.assertEqual(actions, [('buy', (400, 845)), ('sell', '任意干员甲'), ('coins', 0),
                                   ('buy', (800, 845)), ('sell', '任意干员乙'), ('coins', 0), ('D',)])
        self.assertEqual(h.stats['cycles'], 2)
        self.assertFalse(h.running.is_set())

    def test_real_matching_chooses_leftmost_enabled_target(self):
        rng = np.random.default_rng(91)
        a = rng.integers(0, 255, (22, 50), dtype=np.uint8)
        b = rng.integers(0, 255, (22, 50), dtype=np.uint8)
        image = Image.new('RGB', app.SIZE, 'gray')
        image.paste(Image.fromarray(a).convert('RGB'), (370, 930))
        image.paste(Image.fromarray(b).convert('RGB'), (790, 930))
        h = app.Helper.__new__(app.Helper)
        h.active_targets = [OperatorTarget('b', '乙', 'b', template=b), OperatorTarget('a', '甲', 'a', template=a)]
        h.get_purchase_policy().observe(100, .99)
        target, score, point = h.find_operator(image, .93)
        self.assertEqual(target.name, '甲')
        self.assertGreater(score, .99)
        self.assertEqual(point, (395, 941))


if __name__ == '__main__':
    unittest.main()
