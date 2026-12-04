"""Installer-only proxy settings. Never persist credentials or modify network services."""
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
from urllib.parse import urlsplit

PROXY_KEYS = ('http_proxy', 'https_proxy', 'all_proxy', 'ftp_proxy')
ENV_KEYS = {key for base in (*PROXY_KEYS, 'no_proxy') for key in (base, base.upper())}


def validate_url(value):
    if not isinstance(value, str) or not value or len(value) > 4096 or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError('Enter a valid HTTP, HTTPS or SOCKS5 proxy URL')
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() not in ('http', 'https', 'socks5', 'socks5h') or not parsed.hostname or parsed.port is None or not 1 <= parsed.port <= 65535:
            raise ValueError()
        if parsed.path not in ('', '/') or parsed.query or parsed.fragment:
            raise ValueError()
    except ValueError:
        raise ValueError('Proxy URL must include a supported scheme, hostname and port') from None
    return value


def validate_environment(value):
    if not isinstance(value, dict) or set(value) - ENV_KEYS:
        raise ValueError('Invalid proxy settings')
    for key, item in value.items():
        if not isinstance(item, str) or len(item) > 4096 or any(ord(c) < 32 or ord(c) == 127 for c in item):
            raise ValueError('Invalid proxy settings')
        if key.lower() != 'no_proxy':
            validate_url(item)
    return dict(value)


def inherited(environ=None):
    environ = os.environ if environ is None else environ
    result = {}
    for key in (*PROXY_KEYS, 'no_proxy'):
        value = environ.get(key) or environ.get(key.upper())
        if value:
            result[key] = result[key.upper()] = value
    return validate_environment(result)


def gateway_proxy():
    """Read only the existing endpoint through the bounded local control socket."""
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(0.4)
            client.connect('/run/micromodem/control.sock')
            client.sendall(b'{"action":"read-config"}\n')
            data = b''
            while b'\n' not in data:
                part = client.recv(4096)
                if not part or len(data) + len(part) > 32768:
                    return ''
                data += part
        reply = json.loads(data)
        if not reply.get('ok'):
            return ''
        config = reply['result']
        try:
            values = json.loads(config)
        except (ValueError, TypeError):
            values = {}
            for line in config.splitlines():
                key, _, value = line.partition('=')
                if key in ('SOCKS5_ADDR', 'SOCKS5_PORT'):
                    values[key] = value.strip().strip("'\"")
        import ipaddress
        address = str(ipaddress.ip_address(values['SOCKS5_ADDR']))
        host = f'[{address}]' if ':' in address else address
        return validate_url(f"socks5h://{host}:{values['SOCKS5_PORT']}")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ''

def saved_gateway_proxy():
    # Older manual launches may have no accessible control socket. Read only
    # endpoint assignments from their user-owned file; never execute shell code.
    path = Path.home() / '.local/bin/gateway/.env'
    try:
        values = {}
        for line in path.read_text().splitlines():
            key, _, value = line.partition('=')
            if key in ('SOCKS5_ADDR', 'SOCKS5_PORT', 'BUILD_HTTP_PROXY'):
                values[key] = value.strip().strip("'\"")
        if values.get('BUILD_HTTP_PROXY'):
            return validate_url(values['BUILD_HTTP_PROXY'])
        import ipaddress
        address = str(ipaddress.ip_address(values['SOCKS5_ADDR']))
        host = f'[{address}]' if ':' in address else address
        return validate_url(f"socks5h://{host}:{values['SOCKS5_PORT']}")
    except (OSError, ValueError, KeyError):
        return ''


def resolve(mode='auto', url='', bypass='', environ=None):
    if mode == 'direct':
        return {}
    if mode == 'auto':
        result = inherited(environ)
        if any(key in result for key in PROXY_KEYS):
            return result
        url = gateway_proxy() or saved_gateway_proxy()
        if not url:
            return result
    elif mode != 'manual':
        raise ValueError('Invalid proxy mode')
    validate_url(url)
    result = {key: url for base in PROXY_KEYS for key in (base, base.upper())}
    bypass = bypass or 'localhost,127.0.0.1,::1'
    result['no_proxy'] = result['NO_PROXY'] = bypass
    return validate_environment(result)


def read_settings(stream):
    data = stream.readline(32769)
    if not data.endswith(b'\n') or len(data) > 32768:
        raise ValueError('Invalid proxy settings input')
    return validate_environment(json.loads(data))


def apply(settings, *, privileged=False, nixos=False):
    settings = validate_environment(settings)
    for key in ENV_KEYS:
        os.environ.pop(key, None)
    os.environ.update(settings)
    if privileged:
        os.environ['PATH'] = '/run/current-system/sw/bin:/run/wrappers/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'
    if privileged and nixos:
        # Root can access the local store directly. Fetches then use this process's
        # proxy environment, without restarting/reconfiguring the system daemon.
        os.environ['NIX_REMOTE'] = 'local'


def redact(text, settings):
    for value in sorted(set(settings.values()), key=len, reverse=True):
        if value and value not in (settings.get('no_proxy'), settings.get('NO_PROXY')):
            text = text.replace(value, '[installer proxy]')
            try:
                parsed = urlsplit(value)
                if parsed.username is not None:
                    userinfo = parsed.netloc.rsplit('@', 1)[0]
                    text = text.replace(userinfo + '@', '[redacted]@')
            except ValueError:
                pass
    return text


if __name__ == '__main__':
    # Bootstrap only the pinned Qt runtime before the unprivileged wizard starts.
    if os.geteuid() != 0 or sys.argv[1:] != ['--bootstrap-runtime']:
        raise SystemExit('Runtime bootstrap requires administrator authorization')
    settings = read_settings(sys.stdin.buffer)
    apply(settings, privileged=True, nixos=True)
    root = Path(__file__).resolve().parents[2]
    result = subprocess.run(['nix', '--extra-experimental-features', 'nix-command flakes',
                             'build', f'path:{root}#setup-runtime', '--no-link', '--print-out-paths'],
                            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    print(redact(result.stderr, settings), file=sys.stderr, end='', flush=True)
    if result.returncode:
        raise SystemExit(result.returncode)
    print(result.stdout.strip(), flush=True)
