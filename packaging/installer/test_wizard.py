import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
try:
    from PySide6.QtCore import QByteArray
    from PySide6.QtWidgets import QApplication
    import wizard
except ImportError:
    raise unittest.SkipTest('Qt 6 runtime required')

class WizardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.wizard = wizard.Setup()
        self.addCleanup(self.wizard.close)

    def test_cancel_and_close_preserve_qt_done_method(self):
        window = self.wizard
        self.assertTrue(callable(window.done))
        window.show()
        window.reject()
        self.assertFalse(window.isVisible())
        window.show()
        window.finished(1)
        self.assertTrue(callable(window.done))
        window.close()
        self.assertFalse(window.isVisible())

    def test_entry_point_starts_and_holds_single_instance_lock(self):
        from PySide6.QtCore import QLockFile
        with tempfile.TemporaryDirectory() as runtime:
            env = {**os.environ, 'QT_QPA_PLATFORM': 'offscreen', 'XDG_RUNTIME_DIR': runtime}
            proc = subprocess.Popen([sys.executable, str(Path(__file__).with_name('wizard.py'))],
                                    env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
                else:
                    self.fail('Wizard exited during startup: ' + proc.stderr.read().decode())
                lock = QLockFile(str(Path(runtime) / f'micromodem-setup-{os.getuid()}.lock'))
                self.assertFalse(lock.tryLock(0), 'The running wizard must own the lock')
            finally:
                proc.terminate()
                proc.communicate(timeout=5)

    def test_partial_output_and_invalid_events(self):
        window = self.wizard
        chunks = [b'MICROMODEM_PROGRESS {"step":4,', b'"total":6,"label":"Building"}\ncompiler output\n']
        with patch.object(window.proc, 'readAllStandardOutput', side_effect=[QByteArray(c) for c in chunks]):
            window.read_output()
            self.assertEqual(window.overall.value(), 0)
            window.read_output()
        self.assertEqual(window.overall.value(), 3)
        self.assertIn('Building', window.stage.text())
        self.assertIn('compiler output', window.log.toPlainText())
        window.handle_line('MICROMODEM_PROGRESS {"step":999}')
        self.assertEqual(window.overall.value(), 3)

    def test_live_toggle_reaches_backend_and_success_completes_progress(self):
        window = self.wizard
        window.live.setChecked(True)
        with patch.object(window.proc, 'start') as start:
            window.changed(window.progress_id)
        self.assertIn('--live', start.call_args.args[1])
        self.assertIn('--progress-json', start.call_args.args[1])
        window.finished(0)
        self.assertEqual(window.overall.value(), 6)
        self.assertEqual(window.stage.text(), 'Complete')

    def test_uninstall_does_not_request_live_upgrade(self):
        window = self.wizard
        window.live.setChecked(True)
        window.remove.setChecked(True)
        with patch.object(window.proc, 'start') as start:
            window.changed(window.progress_id)
        self.assertNotIn('--live', start.call_args.args[1])
        self.assertIn('--uninstall', start.call_args.args[1])
        window.finished(1)
        self.assertNotEqual(window.overall.value(), 6)

    def test_proxy_crosses_elevation_via_stdin_not_arguments(self):
        import json
        window = self.wizard
        window.proxy_mode.setCurrentIndex(window.proxy_mode.findData('manual'))
        window.proxy_url.setText('http://user:private-password@phone:8228')
        with patch.object(window.proc, 'start') as start:
            window.changed(window.progress_id)
        self.assertNotIn('private-password', repr(start.call_args))
        self.assertIn('--proxy-stdin', start.call_args.args[1])
        with patch.object(window.proc, 'write') as write, patch.object(window.proc, 'closeWriteChannel'):
            window.send_proxy()
        values = json.loads(write.call_args.args[0])
        self.assertEqual(values['HTTPS_PROXY'], 'http://user:private-password@phone:8228')
        window.handle_line('fetch failed via http://user:private-password@phone:8228')
        self.assertNotIn('private-password', window.log.toPlainText())
        window.finished(1)

    def test_direct_connection_overrides_automatic_proxy(self):
        window = self.wizard
        window.auto_proxy = {'HTTPS_PROXY': 'http://phone:8228'}
        window.proxy_mode.setCurrentIndex(window.proxy_mode.findData('direct'))
        self.assertEqual(window.proxy_settings(), {})
