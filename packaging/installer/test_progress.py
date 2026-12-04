import contextlib
import io
import json
import sys
import unittest
from unittest.mock import patch
import backend

class ProgressTests(unittest.TestCase):
    def test_cli_progress_and_child_failure_output(self):
        out = io.StringIO()
        with patch.object(backend, 'PROGRESS_JSON', False), contextlib.redirect_stdout(out):
            backend.progress(4, 'Building the system')
            result = backend.stream_command([sys.executable, '-c', 'print("build diagnostic", flush=True); raise SystemExit(7)'])
        self.assertIn('[4/6] Building the system', out.getvalue())
        self.assertIn('build diagnostic', out.getvalue())
        self.assertEqual(result.returncode, 7)
        self.assertIn('build diagnostic', result.stdout)

    def test_gui_events_are_machine_readable(self):
        out = io.StringIO()
        with patch.object(backend, 'PROGRESS_JSON', True), contextlib.redirect_stdout(out):
            backend.progress(2, 'Copying release')
        event = json.loads(out.getvalue().removeprefix('MICROMODEM_PROGRESS '))
        self.assertEqual(event, {'step': 2, 'total': 6, 'label': 'Copying release'})
