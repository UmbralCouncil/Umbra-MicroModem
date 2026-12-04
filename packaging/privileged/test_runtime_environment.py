import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import helper

class RuntimeEnvironmentTests(unittest.TestCase):
    def test_child_can_write_docker_state_without_access_to_root_home(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / 'state'
            gateway = state / 'gateway'
            gateway.mkdir(parents=True)
            script = '''import json,os,pathlib
home=pathlib.Path(os.environ['HOME'])
config=pathlib.Path(os.environ['DOCKER_CONFIG'])
config.mkdir(mode=0o700,parents=True,exist_ok=True)
(config/'config.json').write_text('{}')
print(json.dumps({'home':str(home),'config':str(config),'written':(config/'config.json').exists()}))
'''
            with patch.object(helper, 'ROOT', gateway):
                result = json.loads(helper.run([sys.executable, '-c', script]))
            self.assertEqual(result['home'], str(state))
            self.assertEqual(result['config'], str(state / 'docker'))
            self.assertTrue(result['written'])
            self.assertNotIn('/root', result.values())
            self.assertEqual((state / 'docker').stat().st_mode & 0o777, 0o700)

class ProcessRecoveryTests(unittest.TestCase):
    def test_hung_start_attempts_bounded_stop_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / 'gateway'
            state.mkdir()
            script = root / 'gateway-script'
            script.write_text(f'#!{sys.executable}\nimport sys,time,pathlib\nif sys.argv[1]=="start": time.sleep(10)\nelse: pathlib.Path({str(root / "cleanup")!r}).write_text("stopped")\n')
            script.chmod(0o755)
            with patch.object(helper, 'ROOT', state), patch.object(helper, 'GATEWAY', script), patch.object(helper, 'RUN_TIMEOUT', 0.1), self.assertRaisesRegex(ValueError, 'timed out'):
                helper.run([str(script), 'start'], gateway=True)
            self.assertEqual((root / 'cleanup').read_text(), 'stopped')

    def test_error_at_end_of_long_output_remains_visible(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = 'print("x"*300000); print("micromodem-gateway: final actionable failure"); raise SystemExit(1)'
            with patch.object(helper, 'ROOT', root / 'gateway'), patch('sys.stderr'), self.assertRaisesRegex(ValueError, 'final actionable failure'):
                helper.run([sys.executable, '-c', script])
