"""Data-only configuration. Never source user-provided configuration as shell code."""
import hashlib
import ipaddress
import json
import os
import re
import tempfile
from pathlib import Path

CONFIG = Path('/etc/micromodem/config.json')
DEFAULTS = dict(SOCKS5_ADDR='', SOCKS5_PORT='8228', ROUTE_HOST='0', DOWNSTREAM_IF='',
                ETHERNET_IF='', DOWNSTREAM_MODE='ethernet', WIFI_SSID='Umbra MicroModem',
                WIFI_CHANNEL='6', WIFI_COUNTRY='US', WIFI_BAND='2.4', WIFI_CLIENT_ISOLATION='1', WIFI_PSK='')
FIVE_GHZ_CHANNELS = set(range(36, 65, 4)) | set(range(100, 145, 4)) | set(range(149, 178, 4))
KEYS = (set(DEFAULTS) - {'WIFI_PSK'}) | {'WIFI_PASSPHRASE'}

def atomic_write(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.new-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)

def load():
    if not CONFIG.exists():
        return dict(DEFAULTS)
    value = json.loads(CONFIG.read_text())
    if 'WIFI_BAND' not in value:
        value['WIFI_BAND'] = '5' if int(value.get('WIFI_CHANNEL', '6')) > 14 else '2.4'
    if 'WIFI_CLIENT_ISOLATION' not in value:
        value['WIFI_CLIENT_ISOLATION'] = '1'
    if set(value) != set(DEFAULTS):
        raise ValueError('Invalid stored configuration')
    return value

def validate(values):
    if not isinstance(values, dict) or set(values) != KEYS:
        raise ValueError('Invalid configuration keys')
    if any(not isinstance(v, str) or len(v) > 256 or any(ord(c) < 32 or ord(c) == 127 for c in v) for v in values.values()):
        raise ValueError('Invalid configuration value')
    if ipaddress.ip_address(values['SOCKS5_ADDR']).version != 4:
        raise ValueError('The gateway currently requires an IPv4 proxy address')
    if not re.fullmatch(r'[0-9]{1,5}', values['SOCKS5_PORT']) or not 1 <= int(values['SOCKS5_PORT']) <= 65535:
        raise ValueError('Invalid proxy port')
    for key in ('DOWNSTREAM_IF', 'ETHERNET_IF'):
        v = values[key]
        if (key == 'DOWNSTREAM_IF' or v) and not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.:-]{0,14}', v):
            raise ValueError('Invalid interface')
    if values['ETHERNET_IF'] and values['ETHERNET_IF'] == values['DOWNSTREAM_IF']:
        raise ValueError('Interfaces must differ')
    if values['ROUTE_HOST'] not in ('0', '1') or values['DOWNSTREAM_MODE'] not in ('wifi', 'ethernet'):
        raise ValueError('Invalid mode')
    if not 1 <= len(values['WIFI_SSID'].encode()) <= 32:
        raise ValueError('SSID must be 1–32 bytes')
    if not re.fullmatch(r'[0-9]{1,3}', values['WIFI_CHANNEL']) or not 1 <= int(values['WIFI_CHANNEL']) <= 196:
        raise ValueError('Invalid channel')
    channel = int(values['WIFI_CHANNEL'])
    if values['WIFI_BAND'] not in ('2.4', '5'):
        raise ValueError('Invalid Wi-Fi band')
    if values['WIFI_CLIENT_ISOLATION'] not in ('0', '1'):
        raise ValueError('Invalid Wi-Fi client isolation setting')
    if (values['WIFI_BAND'] == '2.4' and not 1 <= channel <= 14) or (values['WIFI_BAND'] == '5' and channel not in FIVE_GHZ_CHANNELS):
        raise ValueError('Channel does not match the selected Wi-Fi band')
    if not re.fullmatch(r'[A-Z]{2}', values['WIFI_COUNTRY']):
        raise ValueError('Invalid country')
    password = values['WIFI_PASSPHRASE']
    if password and (not password.isascii() or not 8 <= len(password) <= 63):
        raise ValueError('Wi-Fi password must be 8–63 ASCII characters')

def save(values):
    validate(values)
    old = load()
    password = values['WIFI_PASSPHRASE']
    if not password and old['WIFI_PSK'] and values['WIFI_SSID'] != old['WIFI_SSID']:
        raise ValueError('Enter the password again when changing SSID')
    psk = hashlib.pbkdf2_hmac('sha1', password.encode(), values['WIFI_SSID'].encode(), 4096, 32).hex() if password else old['WIFI_PSK']
    if values['DOWNSTREAM_MODE'] == 'wifi' and not psk:
        raise ValueError('Set a Wi-Fi password before enabling Wi-Fi')
    stored = {k: v for k, v in values.items() if k != 'WIFI_PASSPHRASE'}
    stored['WIFI_PSK'] = psk
    atomic_write(CONFIG, json.dumps(stored, indent=2) + '\n')

def public():
    value = load()
    value.pop('WIFI_PSK')
    value['WIFI_PASSPHRASE'] = ''
    return value

def render(root):
    values = load()
    psk = values.pop('WIFI_PSK')
    # PSK is mounted as a file, never exposed through Docker environment inspection.
    atomic_write(root / 'wifi.psk', psk + '\n')
    values['WIFI_PSK_FILE'] = str(root / 'wifi.psk')
    values['WIFI_SSID_HEX'] = values.pop('WIFI_SSID').encode().hex()
    atomic_write(root / '.env', '\n'.join(f"{k}='{v}'" for k, v in values.items()) + '\n')

def migrate_legacy(path):
    """Read supported legacy assignments as data, never execute them."""
    import shlex
    if CONFIG.exists() or not path.exists():
        return
    values = {k: v for k, v in DEFAULTS.items() if k != 'WIFI_PSK'}
    values['WIFI_PASSPHRASE'] = ''
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        key, sep, source = line.partition('=')
        if not sep or key not in KEYS:
            continue
        parts = shlex.split(source, comments=True)
        if len(parts) > 1:
            raise ValueError('Legacy setting is not a single value; configure it through the desktop')
        values[key] = parts[0] if parts else ''
    if int(values['WIFI_CHANNEL']) > 14:
        values['WIFI_BAND'] = '5'
    save(values)

if __name__ == '__main__':
    import sys
    if sys.argv[1:] == ['--migrate-legacy']:
        migrate_legacy(Path('/var/lib/micromodem/gateway/.env'))
    else:
        raise SystemExit('Use --migrate-legacy to import supported old settings safely')
