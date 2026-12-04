import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import configuration as c
import helper

class ScopeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config = Path(self.temp.name) / 'etc/config.json'
        self.mock = patch.object(c, 'CONFIG', self.config)
        self.mock.start()
        self.addCleanup(self.mock.stop)
        self.values = {k: v for k, v in c.DEFAULTS.items() if k != 'WIFI_PSK'}
        self.values.update(SOCKS5_ADDR='192.168.49.1', DOWNSTREAM_IF='wlan0',
                           DOWNSTREAM_MODE='wifi', WIFI_SSID='IEEE', WIFI_PASSPHRASE='password')

    def test_reject_operations(self):
        for req in ({'action': 'setup-docker'}, {'action': 'setup-linux-docker'},
                    {'action': '/bin/sh'}, {'action': 'start', 'path': '/tmp/evil'},
                    {'action': 'block', 'mac': ';id'}, {'action': 'ping', 'env': {}},
                    {'action': []}, [], {'action': 'save-config', 'values': {'PATH': '/tmp'}}):
            with self.subTest(req=req), self.assertRaises(ValueError):
                helper.dispatch(req)

    def test_validation_is_at_privilege_boundary(self):
        for key, value in [('SOCKS5_ADDR', 'host;id'), ('SOCKS5_PORT', '70000'),
                           ('DOWNSTREAM_IF', 'x\";id'), ('WIFI_SSID', 'x\ny'),
                           ('WIFI_COUNTRY', 'US\n'), ('WIFI_CHANNEL', '999'),
                           ('ROUTE_HOST', '2'), ('WIFI_PASSPHRASE', 'short')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                c.save({**self.values, key: value})
        self.assertFalse(self.config.exists())

    def test_key_derivation_redaction_and_permissions(self):
        c.save(self.values)
        stored = json.loads(self.config.read_text())
        self.assertEqual(stored['WIFI_PSK'], 'f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e')
        self.assertNotIn('password', self.config.read_text())
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        public = json.loads(helper.dispatch({'action': 'read-config'}))
        self.assertEqual(public['WIFI_PASSPHRASE'], '')
        self.assertNotIn('WIFI_PSK', public)
        c.save({**self.values, 'WIFI_PASSPHRASE': ''})
        self.assertEqual(c.load()['WIFI_PSK'], stored['WIFI_PSK'])
        with self.assertRaises(ValueError):
            c.save({**self.values, 'WIFI_PASSPHRASE': '', 'WIFI_SSID': 'other'})

    def test_ssid_shell_characters_are_transported_as_hex(self):
        c.save({**self.values, 'WIFI_SSID': "a'$`\\b"})
        state = Path(self.temp.name) / 'state'
        c.render(state)
        rendered = (state / '.env').read_text()
        self.assertNotIn("a'$", rendered)
        self.assertIn('WIFI_SSID_HEX=', rendered)
        self.assertNotIn('WIFI_PSK=', rendered)
        self.assertEqual((state / 'wifi.psk').stat().st_mode & 0o777, 0o600)

    def test_ping(self):
        self.assertEqual(helper.dispatch({'action': 'ping'}), 'Ready')

if __name__ == '__main__':
    unittest.main()

class MigrationTests(unittest.TestCase):
    setUp = ScopeTests.setUp
    def test_legacy_shell_text_never_executes(self):
        legacy = Path(self.temp.name) / 'legacy.env'
        marker = Path(self.temp.name) / 'executed'
        values = {**self.values, 'WIFI_SSID': f'$(touch {marker})'}
        legacy.write_text('\n'.join(f"{key}='{value}'" for key, value in values.items()))
        # This SSID exceeds 32 bytes on most temp paths, so validation can reject it.
        try:
            c.migrate_legacy(legacy)
        except ValueError:
            pass
        self.assertFalse(marker.exists())

    def test_supported_legacy_values_and_existing_config_preserved(self):
        legacy = Path(self.temp.name) / 'legacy.env'
        legacy.write_text('\n'.join(f"{key}='{value}'" for key, value in self.values.items()))
        c.migrate_legacy(legacy)
        self.assertEqual(c.load()['WIFI_SSID'], 'IEEE')
        legacy.write_text('SOCKS5_ADDR=bad')
        c.migrate_legacy(legacy)
        self.assertEqual(c.load()['SOCKS5_ADDR'], '192.168.49.1')

class BandTests(unittest.TestCase):
    setUp = ScopeTests.setUp

    def test_band_and_channel_must_match(self):
        for band, channel in [('2.4', '36'), ('5', '6'), ('6', '36'), ('5', '37')]:
            with self.subTest(band=band, channel=channel), self.assertRaises(ValueError):
                c.save({**self.values, 'WIFI_BAND': band, 'WIFI_CHANNEL': channel})
        c.save({**self.values, 'WIFI_BAND': '5', 'WIFI_CHANNEL': '36'})
        self.assertEqual(c.load()['WIFI_BAND'], '5')
        self.assertEqual(c.public()['WIFI_CHANNEL'], '36')
        c.render(Path(self.temp.name) / 'state')
        self.assertIn("WIFI_BAND='5'", (Path(self.temp.name) / 'state/.env').read_text())

    def test_older_json_and_legacy_5ghz_settings_keep_band(self):
        c.save({**self.values, 'WIFI_BAND': '5', 'WIFI_CHANNEL': '36'})
        older = json.loads(self.config.read_text())
        older.pop('WIFI_BAND')
        self.config.write_text(json.dumps(older))
        self.assertEqual(c.load()['WIFI_BAND'], '5')
