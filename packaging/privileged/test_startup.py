"""Run the real gateway script with fake network tools; no host changes."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

class StartupTests(unittest.TestCase):
    def test_tunnel_start_failure_triggers_cleanup_and_keeps_error(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            tools = root / 'bin'
            state = root / 'state'
            tools.mkdir()
            state.mkdir()
            (state / '.env').write_text("SOCKS5_ADDR='192.168.49.1'\nDOWNSTREAM_IF='fake0'\nROUTE_HOST='0'\nDOCKER_PROXY_ENABLED='0'\n")
            log = root / 'commands'
            script = f'''#!{sys.executable}
import os,sys
name=os.path.basename(sys.argv[0]); args=sys.argv[1:]
with open(os.environ['TEST_LOG'],'a') as f: f.write(name+' '+' '.join(args)+'\\n')
if name=='id': print('0')
if name=='ip' and args[:3]==['-4','route','get']: print('192.168.49.1 dev upstream0 src 192.168.49.2')
if name=='nmcli' and '-g' in args: print('yes')
if name=='docker' and args[:2]==['compose','version']: print('Docker Compose')
if name=='docker' and 'up' in args: sys.exit(17)
if name=='nft' and 'list' in args: sys.exit(1)
'''
            for tool in ('id', 'ip', 'docker', 'nmcli', 'nft', 'sysctl', 'systemctl', 'rfkill'):
                (tools / tool).write_text(script)
                (tools / tool).chmod(0o755)
            env = {**os.environ, 'PATH': str(tools) + ':' + os.environ['PATH'],
                   'MICROMODEM_STATE_DIR': str(state), 'MICROMODEM_ASSETS_DIR': str(root), 'TEST_LOG': str(log)}
            gateway = Path(__file__).resolve().parents[2] / 'gateway/micromodem-gateway'
            result = subprocess.run(['sh', str(gateway), 'start'], env=env, capture_output=True, text=True, timeout=10)
            # Hosts without TUN fail during preflight, still before any actual host mutation.
            if 'TUN is unavailable' in result.stderr or '/dev/net/tun is unavailable' in result.stderr:
                self.assertNotIn('docker compose up', log.read_text())
            else:
                self.assertEqual(result.returncode, 17, result.stdout + result.stderr)
                self.assertIn(' down', log.read_text())
            self.assertIn('gateway stopped', result.stdout)
