from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

class GatewayRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.tools = self.root / 'tools'
        self.state = self.root / 'state'
        self.tools.mkdir()
        self.state.mkdir()
        script = f'''#!{sys.executable}
import os,sys
name=os.path.basename(sys.argv[0]); args=sys.argv[1:]
with open(os.environ['TEST_LOG'],'a') as out: out.write(name+' '+' '.join(args)+'\\n')
if name=='id': print('0')
if name=='systemctl': sys.exit(3)
if name=='resolvconf': print('systemd 260')
if name=='openresolv-real': print('openresolv 3.17.4')
if name=='docker' and args==['compose','version']: print('Docker Compose')
if name=='docker' and args[:1]==['ps']: print('micromodem-tunnel Up 1 minute\\nmicromodem-downstream Up 1 minute')
if name=='docker' and 'up' in args: sys.exit(17)
if name=='ip' and args[:3]==['-4','route','get']: print('192.168.49.1 dev upstream0 src 192.168.49.2')
if name=='ip' and args[:2]==['rule','show']: print('10900: from all iif fake0 lookup 109')
if name=='nmcli' and '-g' in args: print('yes')
if name=='nft' and 'list' in args: sys.exit(1)
'''
        for name in ('id','systemctl','resolvconf','openresolv-real','docker','ip','nmcli','nft','sysctl','rfkill'):
            path = self.tools / name
            path.write_text(script)
            path.chmod(0o755)
        self.log = self.root / 'commands'
        self.env = {**os.environ, 'PATH': str(self.tools)+':'+os.environ['PATH'], 'TEST_LOG':str(self.log),
                    'MICROMODEM_STATE_DIR':str(self.state), 'MICROMODEM_ASSETS_DIR':str(self.root)}
        self.gateway = Path(__file__).resolve().parents[2] / 'gateway/micromodem-gateway'

    def run_gateway(self, action):
        return subprocess.run(['sh',str(self.gateway),action], env=self.env, capture_output=True, text=True, timeout=10)

    def test_status_needs_no_configuration_or_secret_file(self):
        result = self.run_gateway('status')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('micromodem-tunnel', result.stdout)
        self.assertIn('micromodem-downstream', result.stdout)
        self.assertNotIn('compose', self.log.read_text())
        self.assertFalse((self.state / '.env').exists())

    def test_scoped_gateway_uses_the_existing_gateway_resolver_key(self):
        legacy = Path.home() / '.local/bin/gateway/micromodem-gateway'
        # The live legacy route must be removable during the first scoped start.
        if legacy.exists():
            legacy_key = next(line for line in legacy.read_text().splitlines() if line.startswith('host_dns_key='))
            self.assertIn(legacy_key, self.gateway.read_text())
        self.assertIn('host_dns_key=mm-host0.micromodem', self.gateway.read_text())

    def test_explicit_openresolv_overrides_systemd_compatibility_command(self):
        (self.state / '.env').write_text("SOCKS5_ADDR='192.168.49.1'\nDOWNSTREAM_IF='fake0'\nROUTE_HOST='1'\nDOCKER_PROXY_ENABLED='0'\n")
        self.env['MICROMODEM_RESOLVCONF'] = str(self.tools / 'openresolv-real')
        result = self.run_gateway('start')
        self.assertNotIn('requires active systemd-resolved or openresolv', result.stderr)
        self.assertIn('openresolv-real --version', self.log.read_text())
        self.assertIn('openresolv-real -f -d mm-host0.micromodem', self.log.read_text())
        self.assertIn('openresolv-real -f -d mm-host0', self.log.read_text())
        self.assertNotIn('\nresolvconf --version', '\n'+self.log.read_text())
        if '/dev/net/tun is unavailable' not in result.stderr:
            self.assertEqual(result.returncode, 17, result.stdout+result.stderr)
            self.assertIn('compose --project-name micromodem', self.log.read_text())
