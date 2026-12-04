from pathlib import Path
import os
import signal
import subprocess
import sys
import tempfile
import unittest

class DownstreamSupervisionTests(unittest.TestCase):
    def test_ap_or_dns_failure_stops_the_entire_container_process_tree(self):
        original = (Path(__file__).resolve().parents[2] / 'gateway/downstream/entrypoint.sh').read_text()
        for failing, mode, code in [('hostapd','wifi',7), ('unbound','ethernet',9)]:
            with self.subTest(service=failing), tempfile.TemporaryDirectory() as name:
                root=Path(name); tools=root/'tools'; tools.mkdir()
                script=root/'entrypoint.sh'
                script.write_text(original.replace('/tmp/',str(root)+'/').replace('/run/secrets/wifi_psk',str(root/'wifi.psk')))
                (root/'wifi.psk').write_text('a'*64)
                for service in ('hostapd','unbound','dnsmasq'):
                    tool=tools/service
                    tool.write_text(f'#!{sys.executable}\nimport os,time\nfrom pathlib import Path\nPath({str(root / (service+".pid"))!r}).write_text(str(os.getpid()))\n'+(f'raise SystemExit({code})\n' if service==failing else 'time.sleep(30)\n'))
                    tool.chmod(0o755)
                env={**os.environ,'PATH':str(tools)+':'+os.environ['PATH'],'DOWNSTREAM_IF':'fake0','DOWNSTREAM_MODE':mode,'WIFI_SSID_HEX':'74657374'}
                proc=subprocess.Popen(['sh',str(script)],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
                try:
                    out,err=proc.communicate(timeout=5)
                    self.assertEqual(proc.returncode,code,(out+err).decode())
                    self.assertIn(failing+' exited unexpectedly',err.decode())
                    for pidfile in root.glob('*.pid'):
                        with self.assertRaises(ProcessLookupError):
                            os.kill(int(pidfile.read_text()),0)
                finally:
                    if proc.poll() is None:
                        os.killpg(proc.pid,signal.SIGKILL)
                        proc.communicate(timeout=5)
