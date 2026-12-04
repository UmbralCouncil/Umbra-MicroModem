#!/usr/bin/python3
"""Bounded JSON-line RPC over a systemd-owned, group-restricted socket."""
import json
import os
import re
import socket
import struct
import subprocess
import time
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import configuration
import workloads

ROOT = Path('/var/lib/micromodem/gateway')
GATEWAY = Path('/usr/libexec/micromodem/micromodem-gateway')
ASSETS = Path('/usr/share/micromodem/gateway')
LEGACY_GATEWAY = Path('/usr/libexec/micromodem/legacy-gateway')
RESOLVCONF = 'resolvconf'
ACTIONS = {'start', 'stop', 'restart', 'status', 'setup-docker-proxy'}
DEVICES = {'block', 'unblock', 'enable-ssh', 'disable-ssh'}
KEYS = configuration.KEYS
RUN_TIMEOUT = 300
CLEANUP_TIMEOUT = 30

def dispatch(req):
    if not isinstance(req, dict):
        raise ValueError('Invalid request')
    action = req.get('action')
    if not isinstance(action, str):
        raise ValueError('Invalid action')
    if action == 'workloads' and set(req) == {'action'}:
        return json.dumps(workloads.discover(run))
    if action == 'route-workload' and set(req) == {'action', 'target', 'enable'}:
        if legacy_active():
            raise ValueError('Workload routing becomes available after the next planned gateway restart')
        return workloads.apply(req, run, lambda op: run([str(GATEWAY), op], gateway=True), ROOT)
    if action == 'ping' and set(req) == {'action'}:
        return 'Ready'
    if action == 'read-config' and set(req) == {'action'}:
        return json.dumps(configuration.public())
    if action == 'save-config' and set(req) == {'action', 'values'}:
        configuration.save(req['values'])
        return 'Configuration saved.'
    if action == 'docker-check' and set(req) == {'action'}:
        return run(['docker', 'info', '--format', '{{.ServerVersion}}'])
    if action == 'leases' and set(req) == {'action'}:
        return run(['docker', 'exec', 'micromodem-downstream', 'cat', '/tmp/dnsmasq.leases'])
    if action == 'logs' and set(req) == {'action'}:
        return '\n'.join(run(['docker', 'logs', '--tail', '80', name]) for name in ('micromodem-tunnel', 'micromodem-downstream'))
    if action == 'policies' and set(req) == {'action'}:
        return json.dumps({name: (ROOT / name).read_text() if (ROOT / name).exists() else '' for name in ('blocked-clients', 'ssh-clients')})
    args = [action] if isinstance(action, str) else []
    if action in ACTIONS and set(req) == {'action'}:
        pass
    elif action in DEVICES and set(req) == {'action', 'mac'} and isinstance(req['mac'], str) and re.fullmatch(r'(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}', req['mac']):
        args.append(req['mac'])
    else:
        raise ValueError('Unsupported operation; Docker installation and group grants require administrator setup')
    if action in ('stop', 'restart') and (workloads.routed() or (ROOT / 'route-waydroid').exists()):
        raise ValueError('Disable routed services before stopping or restarting the gateway')
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if action == 'status':
        return run([str(GATEWAY), 'status'], gateway=True)
    if legacy_active() and action in ({'status', 'stop'} | DEVICES):
        if not LEGACY_GATEWAY.exists():
            raise ValueError('Legacy gateway compatibility assets are missing')
        return run([str(LEGACY_GATEWAY), *args], gateway=True)
    if action == 'restart':
        if legacy_active():
            run([str(LEGACY_GATEWAY), 'stop'], gateway=True)
        elif (ROOT / '.env').exists():
            run([str(GATEWAY), 'stop'], gateway=True)
        configuration.render(ROOT)
        args = ['start']
    elif action in ('start', 'setup-docker-proxy'):
        if Path('/sys/class/net/mm-tun0').exists():
            raise ValueError('Gateway is already running; use Restart to apply new settings')
        configuration.render(ROOT)
    elif not (ROOT / '.env').exists():
        return 'Umbra MicroModem gateway is not running.'
    return run([str(GATEWAY), *args], gateway=True)

def legacy_active():
    env = ROOT / '.env'
    return (Path('/sys/class/net/mm-tun0').exists() and env.exists()
            and 'WIFI_PSK_FILE=' not in env.read_text())

def run(args, gateway=False, cleanup=False):
    env = {'PATH': '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
           'HOME': str(ROOT.parent), 'DOCKER_CONFIG': str(ROOT.parent / 'docker')}
    if gateway:
        env.update(MICROMODEM_STATE_DIR=str(ROOT), MICROMODEM_ASSETS_DIR=str(ASSETS),
                   MICROMODEM_RESOLVCONF=RESOLVCONF)
    with __import__('tempfile').TemporaryFile() as output:
        proc = subprocess.Popen(args, cwd=ROOT if ROOT.exists() else '/', env=env,
                                stdout=output, stderr=output, start_new_session=True,
                                preexec_fn=limit_output)
        try:
            proc.wait(timeout=CLEANUP_TIMEOUT if cleanup else RUN_TIMEOUT)
        except subprocess.TimeoutExpired:
            import signal
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            if gateway and not cleanup and len(args) > 1 and args[1] in ('start', 'restart'):
                try:
                    run([str(GATEWAY), 'stop'], gateway=True, cleanup=True)
                except Exception as error:
                    print(f'Timeout cleanup failed: {error}', file=sys.stderr, flush=True)
                    raise ValueError('Gateway operation timed out and cleanup failed; inspect journalctl -u micromodem.service') from None
            raise ValueError('Gateway operation timed out')
        size = output.seek(0, os.SEEK_END)
        output.seek(max(0, size - 262144))
        text = output.read(262144).decode(errors='replace')
    if proc.returncode:
        print(text, file=sys.stderr, flush=True)
        for line in reversed(text.splitlines()):
            if line.startswith('micromodem-gateway: '):
                raise ValueError(line[:400] + '; details: journalctl -u micromodem.service')
        raise ValueError('Gateway operation failed; inspect journalctl -u micromodem.service')
    return text

def limit_output():
    import resource
    resource.setrlimit(resource.RLIMIT_FSIZE, (2_000_000, 2_000_000))

def read_request(conn, timeout=5, limit=16384):
    deadline = time.monotonic() + timeout
    data = b''
    while b'\n' not in data:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Request deadline exceeded')
        conn.settimeout(remaining)
        part = conn.recv(min(4096, limit + 1 - len(data)))
        if not part or len(data) + len(part) > limit:
            raise ValueError('Invalid request size')
        data += part
    if data.count(b'\n') != 1 or not data.endswith(b'\n'):
        raise ValueError('One request per connection required')
    return json.loads(data)

def main():
    if os.environ.get('LISTEN_PID') != str(os.getpid()) or os.environ.get('LISTEN_FDS') != '1':
        raise RuntimeError('Requires systemd socket activation')
    listener = socket.socket(fileno=3)
    while True:
        conn, _ = listener.accept()
        with conn:
            conn.settimeout(5)
            try:
                # Credentials are supplied by the kernel; socket mode controls admission.
                pid, uid, gid = struct.unpack('3i', conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                response = {'ok': True, 'result': dispatch(read_request(conn))}
            except Exception as error:
                response = {'ok': False, 'error': str(error)}
            try:
                conn.sendall(json.dumps(response).encode() + b'\n')
            except OSError:
                pass

if __name__ == '__main__':
    main()
