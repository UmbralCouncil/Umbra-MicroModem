import io
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import patch
import network

class ProxyTests(unittest.TestCase):
    def test_inherits_uppercase_and_lowercase_without_changing_schemes(self):
        values = network.resolve(environ={'HTTPS_PROXY': 'http://phone:8228', 'all_proxy': 'socks5h://phone:1080', 'NO_PROXY': 'localhost'})
        self.assertEqual(values['https_proxy'], 'http://phone:8228')
        self.assertEqual(values['ALL_PROXY'], 'socks5h://phone:1080')
        self.assertEqual(values['no_proxy'], 'localhost')

    def test_automatic_gateway_fallback_and_explicit_direct_override(self):
        with patch.object(network, 'gateway_proxy', return_value='socks5h://192.168.49.1:8228'):
            self.assertEqual(network.resolve(environ={})['http_proxy'], 'socks5h://192.168.49.1:8228')
            self.assertEqual(network.resolve('direct', environ={'HTTPS_PROXY':'http://phone:8228'}), {})

    def test_invalid_or_injected_settings_rejected(self):
        for url in ('file:///etc/passwd', 'http://phone:99999', 'http://phone:80\nINJECT=1', 'http://phone:80/path', 'phone:8228'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                network.resolve('manual', url)
        with self.assertRaises(ValueError):
            network.validate_environment({'LD_PRELOAD':'/tmp/evil'})
        with self.assertRaises(ValueError):
            network.read_settings(io.BytesIO(b'x' * 32769))

    def test_stdin_transport_process_environment_and_redaction(self):
        url = 'http://username:private-password@phone:8228'
        values = network.resolve('manual', url)
        decoded = network.read_settings(io.BytesIO((json.dumps(values) + '\n').encode()))
        with patch.dict(os.environ, {'HTTPS_PROXY':'http://stale:80', 'NIX_REMOTE':'daemon'}, clear=True):
            network.apply(decoded, privileged=True, nixos=True)
            child = subprocess.run([sys.executable, '-c', 'import os,json; print(json.dumps({k:os.getenv(k) for k in ("http_proxy","HTTPS_PROXY","NIX_REMOTE")}))'], text=True, capture_output=True, check=True)
        child_env = json.loads(child.stdout)
        self.assertEqual(child_env['http_proxy'], url)
        self.assertEqual(child_env['HTTPS_PROXY'], url)
        self.assertEqual(child_env['NIX_REMOTE'], 'local')
        self.assertNotIn('private-password', network.redact('failed via '+url, values))
        with patch.dict(os.environ, values, clear=True):
            network.apply({})
            self.assertNotIn('HTTPS_PROXY', os.environ)
