from io import BytesIO
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image

import wuyou_helper as app
import test_wuyou_helper
from emulator_controller import AdbEmulator, EmulatorSettings, select_serial


def reply(data=b''):
    return SimpleNamespace(returncode=0, stdout=data, stderr=b'')


def screenshot(size=(1280, 720)):
    buffer = BytesIO()
    Image.new('RGB', size, 'gold').save(buffer, format='PNG')
    return buffer.getvalue()


def controller(runner, **settings):
    defaults = dict(enabled=True, title='雷电模拟器', sell_key='Q', refresh_point=(1500, 650))
    with patch('emulator_controller.shutil.which', return_value='adb.exe'):
        return AdbEmulator(EmulatorSettings(**(defaults | settings)), 42, app.SIZE, runner)


class AdbControllerTests(unittest.TestCase):
    def test_only_local_ready_instances_are_selected(self):
        self.assertEqual(select_serial('phone\tdevice\nemulator-5554\tdevice'), 'emulator-5554')
        with self.assertRaisesRegex(RuntimeError, '唯一'):
            select_serial('emulator-5554\tdevice\n127.0.0.1:7555\tdevice')
        with self.assertRaisesRegex(ValueError, '本机'):
            EmulatorSettings(serial='192.168.1.2:5555').validate()

    def test_connect_then_capture_and_touch_use_same_serial_and_native_coordinates(self):
        runner = Mock(side_effect=[reply(), reply(), reply(b'127.0.0.1:5555\tdevice'), reply(screenshot()),
                                   reply(), reply()])
        emulator = controller(runner, serial='127.0.0.1:5555')
        emulator.connect()
        self.assertEqual(emulator.capture().size, app.SIZE)
        emulator.tap((840, 502))
        emulator.swipe((840, 502), (1679, 1003), .4)
        commands = [call.args[0] for call in runner.call_args_list]
        self.assertEqual(commands[1], ['adb.exe', 'connect', '127.0.0.1:5555'])
        prefix = ['adb.exe', '-s', '127.0.0.1:5555']
        self.assertEqual(commands[3], prefix+['exec-out', 'screencap', '-p'])
        self.assertEqual(commands[4], prefix+['shell', 'input', 'tap', '640', '360'])
        self.assertEqual(commands[5], prefix+['shell', 'input', 'swipe', '640', '360', '1279', '719', '400'])

    def test_resolution_change_interrupts_run(self):
        runner = Mock(side_effect=[reply(b'emulator-5554\tdevice'), reply(screenshot()), reply(screenshot((1920, 1080)))])
        emulator = controller(runner)
        emulator.connect()
        emulator.capture()
        with self.assertRaisesRegex(RuntimeError, '分辨率已变化'):
            emulator.capture()


class HelperEmulatorTests(unittest.TestCase):
    setUp = test_wuyou_helper.HelperTests.setUp

    def test_refresh_uses_touch_while_sale_uses_user_mapped_host_key(self):
        runner = Mock(return_value=reply())
        emulator = controller(runner)
        emulator.serial, emulator.raw_size = 'emulator-5554', (1280, 720)
        with patch.object(self.helper, 'wait', return_value=True), patch.object(app, 'keyboard_event') as key:
            self.assertTrue(self.helper.refresh(emulator))
            self.assertTrue(self.helper.press_key(emulator, 0x58, 'X'))
        self.assertEqual(runner.call_args.args[0][-4:], ['input', 'tap', '1143', '466'])
        self.assertEqual([call.args[0] for call in key.call_args_list], [ord('Q'), ord('Q')])
        self.assertTrue(key.call_args.kwargs['up'])

    def test_window_focus_loss_prevents_emulator_touch_and_capture(self):
        runner = Mock(return_value=reply())
        emulator = controller(runner)
        emulator.serial, emulator.raw_size = 'emulator-5554', (1280, 720)
        self.win.GetForegroundWindow.return_value = 99
        self.assertFalse(self.helper.click(emulator, (500, 400), count=2))
        with self.assertRaisesRegex(RuntimeError, '不在前台'):
            app.capture(emulator)
        runner.assert_not_called()

    def test_free_protection_prevents_emulator_refresh_on_unverified_frame(self):
        runner = Mock(return_value=reply())
        emulator = controller(runner)
        emulator.serial, emulator.raw_size = 'emulator-5554', (1280, 720)
        frame = Image.new('RGB', app.SIZE, 'black')
        with patch.object(app, 'capture', return_value=frame), patch.object(self.helper, 'wait', return_value=True):
            with self.assertRaisesRegex(RuntimeError, '未点击刷新'):
                self.helper.ensure_free(emulator, frame)
        runner.assert_not_called()

    def test_stop_between_taps_prevents_second_touch(self):
        runner = Mock(return_value=reply())
        emulator = controller(runner)
        emulator.serial, emulator.raw_size = 'emulator-5554', (1280, 720)
        with patch.object(self.helper, 'wait', return_value=False):
            self.assertFalse(self.helper.click(emulator, (500, 400), count=2))
        runner.assert_called_once()
