#!/usr/bin/env python3
"""Shared CLI/Qt installation backend. Installs only the reviewed release payload."""
import argparse
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import sys
import time
import threading
import fcntl
from contextlib import contextmanager
sys.path.insert(0, str(Path(__file__).resolve().parent))
import network
from transaction import FileTransaction

SOURCE = Path(__file__).resolve().parents[2]
PROGRESS_JSON = False
STARTED_AT = time.monotonic()
PROXY_SETTINGS = {}

@contextmanager
def installation_lock(path=None):
    path = Path('/run/lock/micromodem-installer.lock') if path is None else path
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        if os.fstat(fd).st_uid != os.geteuid():
            raise ValueError('Installer lock is owned by another user')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('Another Umbra MicroModem install or update is already running') from None
        yield
    finally:
        os.close(fd)


def elapsed():
    seconds = int(time.monotonic() - STARTED_AT)
    return f'{seconds // 60:02d}:{seconds % 60:02d}'

def progress(step, label, total=6):
    if PROGRESS_JSON:
        print('MICROMODEM_PROGRESS ' + json.dumps({'step': step, 'total': total, 'label': label}), flush=True)
    else:
        print(f'[{elapsed()}] [{step}/{total}] {label}', flush=True)

def stream_command(args):
    proc = subprocess.Popen(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=1)
    captured = []
    captured_size = 0
    truncated = False
    stopped = threading.Event()
    def heartbeat():
        while not stopped.wait(10):
            print(f'[{elapsed()}] {Path(args[0]).name} is still running…', file=sys.stderr, flush=True)
    if not PROGRESS_JSON:
        threading.Thread(target=heartbeat, daemon=True).start()
    try:
        for line in proc.stdout:
            line = network.redact(line, PROXY_SETTINGS)
            print(line, end='', flush=True)
            if captured_size < 4_000_000:
                captured.append(line)
                captured_size += len(line)
            else:
                truncated = True
        result = subprocess.CompletedProcess(args, proc.wait(), ''.join(captured))
        result.output_truncated = truncated
        return result
    finally:
        stopped.set()
        proc.stdout.close()

def copy_tree(source, dest):
    # Do not follow archive symlinks into root-owned destinations.
    if source.is_symlink():
        raise ValueError('Symlink payload root is not allowed')
    for path in source.rglob('*'):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError(f'Symlink not permitted in setup payload: {path}')
    shutil.copytree(source, dest, dirs_exist_ok=True)
    for path in [dest, *dest.rglob('*')]:
        os.chown(path, 0, 0)
        os.chmod(path, 0o755 if path.is_dir() or path.stat().st_mode & 0o111 else 0o644)

def run(*args):
    result = stream_command(list(args))
    result.check_returncode()

def install(args):
    progress(1, 'Checking platform, permissions and prerequisites')
    if os.geteuid() != 0:
        raise ValueError('Run this backend through sudo or pkexec')
    user = pwd.getpwnam(args.user)
    if user.pw_uid == 0:
        raise ValueError('Choose a non-root desktop user')
    if args.uninstall:
        return uninstall(args)
    if Path('/sys/class/net/mm-tun0').exists() and not args.live:
        raise ValueError('Stop the gateway first, or use --live on NixOS to preserve it')
    if args.live and not Path('/etc/NIXOS').exists():
        raise ValueError('Live upgrades are currently supported only on NixOS')
    if not (SOURCE / 'desktop/app/dist-electron/main.cjs').is_file():
        raise ValueError('Use a built setup archive; this source checkout has no desktop payload')
    if Path('/etc/NIXOS').exists():
        install_nixos(args)
    else:
        install_fhs(args)
    progress(6, 'Installation complete')
    print('Installation complete. Sign out and back in, then launch micromodem-gui.', flush=True)

def install_nixos(args):
    flake, sep, host = args.flake.rpartition('#')
    if not sep or not re.fullmatch(r'[A-Za-z0-9_-]+', host):
        raise ValueError('Specify a local flake path and host, for example /etc/nixos/umbra#umbra-migration')
    target = Path(flake).resolve()
    logical = Path(flake).absolute()
    if not target.is_dir() or not (logical == Path('/etc/nixos') or Path('/etc/nixos') in logical.parents):
        raise ValueError('NixOS flake must be a local directory beneath /etc/nixos')
    if not re.fullmatch(r'/[A-Za-z0-9_./-]+', str(target)):
        raise ValueError('The flake path contains unsupported characters')
    config = target / 'flake.nix'
    text = config.read_text()
    original_text = text
    marker = f'nixosConfigurations.{host} ='
    if marker not in text:
        raise ValueError('Cannot locate the selected host in flake.nix; import micromodem.nix manually')
    text = text.replace('./micromodem/packaging/privileged/nixos.nix', './micromodem.nix')
    start = text.index(marker)
    match = re.search(r'\bmodules\s*=\s*\[', text[start:])
    if not match:
        raise ValueError('Cannot locate modules list; import micromodem.nix manually')
    pos = start + match.end()
    # Versioned root-owned snapshots make upgrades independent of the extracted tar directory.
    snapshot = target / ('micromodem-release-' + str(time.time_ns()))
    progress(2, 'Copying the trusted release snapshot')
    snapshot.mkdir(mode=0o755)
    for name in ('packaging', 'gateway', 'desktop', 'icons'):
        copy_tree(SOURCE / name, snapshot / name)
    if getattr(args, 'live', False):
        capture_legacy(snapshot)
    old_text = original_text
    progress(3, 'Backing up and preparing NixOS configuration')
    fragment = target / 'micromodem.nix'
    old_fragment = fragment.read_text() if fragment.exists() else None
    if fragment.exists():
        shutil.copy2(fragment, target / ('micromodem.nix.backup-' + str(time.time_ns())))
    if old_fragment is not None:
        replacement = './' + snapshot.name + '/packaging/privileged/nixos.nix'
        updated, count = re.subn(r'\./micromodem-release-[0-9]+/packaging/privileged/nixos\.nix',
                                 replacement, old_fragment)
        if count != 1:
            raise ValueError('Existing micromodem.nix has a custom import; preserve it and update its source path manually')
        fragment.write_text(updated)
    else:
        fragment.write_text('{ ... }: {\n  imports = [ ' + './' + snapshot.name + '/packaging/privileged/nixos.nix' + ' ];\n'
                            '  services.micromodem = { enable = true; installDesktop = true; users = [ ' + json.dumps(args.user) + ' ]; };\n}\n')
    os.chmod(fragment, 0o644)
    if './micromodem.nix' not in text[pos:pos + 500]:
        backup = target / ('flake.nix.backup-' + str(time.time_ns()))
        shutil.copy2(config, backup)
        config.write_text(text[:pos] + '\n        ./micromodem.nix' + text[pos:])
    elif text != original_text:
        shutil.copy2(config, target / ('flake.nix.backup-' + str(time.time_ns())))
        config.write_text(text)
    try:
        if getattr(args, 'live', False):
            progress(4, 'Building the system and checking the live activation plan')
            verify_live_activation('path:' + str(target) + '#' + host)
        else:
            progress(4, 'Preparing the NixOS system build')
        progress(5, 'Building and activating the system configuration')
        run('nixos-rebuild', 'switch', '--flake', 'path:' + str(target) + '#' + host)
    except Exception:
        config.write_text(old_text)
        if old_fragment is not None:
            fragment.write_text(old_fragment)
        else:
            fragment.unlink(missing_ok=True)
        raise

def capture_legacy(snapshot):
    state = Path('/var/lib/micromodem/gateway')
    env = state / '.env'
    if not Path('/sys/class/net/mm-tun0').exists() or not env.exists() or 'WIFI_PSK_FILE=' in env.read_text():
        return
    # Only trusted code/build assets enter the store, never credentials or config.
    dest = snapshot / 'gateway-legacy'
    dest.mkdir(mode=0o755)
    for name in ('micromodem-gateway', 'compose.yml'):
        source = (state / name).resolve(strict=True)
        if not str(source).startswith('/nix/store/'):
            raise ValueError('Live upgrade requires the prior trusted Nix assets')
        shutil.copy2(source, dest / name)
        if name == 'micromodem-gateway':
            script = (dest / name).read_text()
            (dest / name).write_text('#!/bin/sh\n' + script.split('\n', 1)[1])
    source = (state / 'downstream').resolve(strict=True)
    if not str(source).startswith('/nix/store/'):
        raise ValueError('Untrusted legacy downstream assets')
    copy_tree(source, dest / 'downstream')

def verify_live_activation(flake):
    result = stream_command(['nixos-rebuild', 'dry-activate', '--flake', flake])
    if getattr(result, 'output_truncated', False):
        raise ValueError('Activation output exceeded the inspection limit; no live switch was attempted')
    if getattr(result, 'returncode', 0):
        raise ValueError('Dry activation failed; no live switch was attempted')
    allowed = {'micromodem.service', 'micromodem.socket', 'systemd-tmpfiles-resetup.service',
               'sysinit-reactivation.target', 'nixos-activation.service'}
    for line in result.stdout.splitlines():
        if any(word in line.lower() for word in ('restart', 'stop', 'start', 'reload')):
            units = re.findall(r'[A-Za-z0-9_@.:-]+\.(?:service|socket|target|mount|timer)', line)
            unknown = set(units) - allowed
            if unknown:
                raise ValueError('Live upgrade refused: activation would affect ' + ', '.join(sorted(unknown)))
    if not any(word in result.stdout.lower() for word in ('would', 'following')):
        raise ValueError('Cannot verify activation plan; refusing a live switch')

def install_fhs(args):
    progress(2, 'Checking host tools and Docker Compose')
    if Path('/sys/class/net/mm-tun0').exists():
        raise ValueError('Stop the gateway in the app before upgrading the FHS installation')
    for tool in ('systemctl', 'docker', 'ip', 'nft', 'cmp', 'python3', 'groupadd', 'usermod'):
        if not shutil.which(tool):
            raise ValueError(f'Install required dependency first: {tool}')
    compose = subprocess.run(['docker', 'compose', 'version'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if compose.returncode and not shutil.which('docker-compose'):
        raise ValueError('Install Docker Compose before setup')
    if not Path('/run/systemd/system').exists():
        raise ValueError('The FHS installer currently requires systemd')
    previous_active = {unit: subprocess.run(['systemctl', 'is-active', '--quiet', unit]).returncode == 0
                       for unit in ('micromodem.service', 'micromodem.socket')}
    if any(previous_active.values()):
        run('systemctl', 'stop', 'micromodem.service', 'micromodem.socket')
    try:
        with FileTransaction(copy_tree) as files:
            progress(3, 'Installing desktop, helper and trusted gateway assets')
            files.tree(SOURCE / 'desktop', '/usr/local/lib/micromodem')
            files.tree(SOURCE / 'gateway', '/usr/share/micromodem/gateway')
            def patch_helper(stage):
                helper = stage / 'helper.py'
                helper.write_text(helper.read_text().replace('/usr/libexec/micromodem/micromodem-gateway', '/usr/local/libexec/micromodem/micromodem-gateway'))
                shutil.copy2(SOURCE / 'gateway/micromodem-gateway', stage / 'micromodem-gateway')
                backend = SOURCE / 'packaging/rust-backend/bin/micromodem-helper-rs'
                if not backend.is_file():
                    raise ValueError('Setup archive is missing the Rust backend binary')
                shutil.copy2(backend, stage / 'micromodem-helper-rs')
                (stage / 'micromodem-helper-rs').chmod(0o755)
            files.tree(SOURCE / 'packaging/privileged', '/usr/local/libexec/micromodem', transform=patch_helper)
            for path in ('/etc/micromodem', '/var/lib/micromodem/gateway'):
                Path(path).mkdir(parents=True, exist_ok=True, mode=0o700)
                os.chmod(path, 0o700)
            files.file(SOURCE / 'packaging/installer/desktop-launcher', '/usr/local/bin/micromodem-gui', mode=0o755)
            files.file(SOURCE / 'packaging/installer/micromodem.desktop', '/usr/local/share/applications/micromodem.desktop')
            files.file(SOURCE / 'icons/icon.png', '/usr/local/share/icons/hicolor/256x256/apps/micromodem.png')
            progress(4, 'Preparing protected configuration and user authorization')
            import grp
            try:
                grp.getgrnam('micromodem')
            except KeyError:
                run('groupadd', '--system', 'micromodem')
            run('usermod', '-aG', 'micromodem', args.user)
            for name in ('micromodem.service', 'micromodem.socket'):
                files.file(SOURCE / 'packaging/privileged' / name, Path('/etc/systemd/system') / name)
            progress(5, 'Registering system services')
            run('systemctl', 'daemon-reload')
            run('systemctl', 'enable', '--now', 'docker.service', 'micromodem.socket')
            run('systemctl', 'start', 'micromodem.service')
    except Exception:
        # Restore the prior code/unit files before restarting the previous control service.
        try:
            run('systemctl', 'stop', 'micromodem.service', 'micromodem.socket')
        except Exception:
            pass
        try:
            run('systemctl', 'daemon-reload')
            for unit, active in previous_active.items():
                if active:
                    run('systemctl', 'start', unit)
        except Exception as error:
            print(f'Previous service could not be restored automatically: {error}', file=sys.stderr)
        raise


def uninstall(args):
    progress(2, 'Checking uninstall prerequisites')
    if Path('/sys/class/net/mm-tun0').exists():
        raise ValueError('Stop the gateway and disable workload routes in the app before uninstalling')
    if Path('/etc/NIXOS').exists():
        flake, sep, host = args.flake.rpartition('#')
        if not sep or not re.fullmatch(r'[A-Za-z0-9_-]+', host):
            raise ValueError('Specify the local flake and host')
        target = Path(flake).resolve()
        logical = Path(flake).absolute()
        if not (logical == Path('/etc/nixos') or Path('/etc/nixos') in logical.parents):
            raise ValueError('Expected a flake beneath /etc/nixos')
        config = target / 'flake.nix'
        old = config.read_text()
        if './micromodem.nix' not in old:
            raise ValueError('No setup-generated Umbra MicroModem import found')
        backup = target / ('flake.nix.backup-' + str(time.time_ns()))
        shutil.copy2(config, backup)
        progress(3, 'Backing up and removing the setup module import')
        config.write_text(old.replace('./micromodem.nix', ''))
        try:
            progress(4, 'Building the system without Umbra MicroModem')
            run('nixos-rebuild', 'switch', '--flake', 'path:' + str(target) + '#' + host)
        except Exception:
            config.write_text(old)
            raise
        print('Removed module import. Source snapshots and secrets are preserved.')
    else:
        progress(3, 'Stopping and unregistering Umbra MicroModem control services')
        run('systemctl', 'disable', '--now', 'micromodem.socket', 'micromodem.service')
        for name in ('micromodem.socket', 'micromodem.service'):
            (Path('/etc/systemd/system') / name).unlink(missing_ok=True)
        progress(4, 'Removing installed program files')
        for name in ('/usr/local/lib/micromodem', '/usr/local/libexec/micromodem', '/usr/share/micromodem/gateway'):
            path = Path(name)
            if path.exists():
                if path.is_symlink() or path.stat().st_uid != 0:
                    raise ValueError('Refusing to remove an unexpected installation path')
                shutil.rmtree(path)
        for name in ('/usr/local/bin/micromodem-gui', '/usr/local/share/applications/micromodem.desktop',
                     '/usr/local/share/icons/hicolor/256x256/apps/micromodem.png'):
            Path(name).unlink(missing_ok=True)
        run('systemctl', 'daemon-reload')
        print('Removed installed files. Configuration, group membership and Docker are preserved.')
    progress(5, 'Finalizing removal; preserving settings and secrets')
    progress(6, 'Uninstall complete; settings and secrets preserved')
    print('Uninstall complete. Secrets were not deleted.')


def main():
    global PROGRESS_JSON, PROXY_SETTINGS
    p = argparse.ArgumentParser(description='Install the Umbra MicroModem setup archive')
    p.add_argument('--user', required=True)
    p.add_argument('--progress-json', action='store_true', help=argparse.SUPPRESS)
    p.add_argument('--proxy', help='HTTP/HTTPS/SOCKS5 proxy URL for installer downloads')
    p.add_argument('--no-proxy', action='store_true', help='Use direct connections for installer downloads')
    p.add_argument('--proxy-bypass', default='', help='Comma-separated proxy bypass hosts')
    p.add_argument('--proxy-stdin', action='store_true', help=argparse.SUPPRESS)
    p.add_argument('--live', action='store_true', help='NixOS: preserve running gateway and preflight activation')
    p.add_argument('--uninstall', action='store_true', help='Remove installed code; preserve configuration and secrets')
    p.add_argument('--flake', default='/etc/nixos/umbra#umbra-migration')
    args = p.parse_args()
    PROGRESS_JSON = args.progress_json
    try:
        if args.proxy_stdin:
            if args.proxy or args.no_proxy:
                raise ValueError('Conflicting proxy settings')
            PROXY_SETTINGS = network.read_settings(sys.stdin.buffer)
        else:
            if args.proxy and args.no_proxy:
                raise ValueError('Choose --proxy or --no-proxy')
            mode = 'direct' if args.no_proxy else ('manual' if args.proxy else 'auto')
            PROXY_SETTINGS = network.resolve(mode, args.proxy or '', args.proxy_bypass)
        network.apply(PROXY_SETTINGS, privileged=os.geteuid() == 0, nixos=Path('/etc/NIXOS').exists())
        if os.geteuid() != 0:
            raise ValueError('Run setup through sudo or pkexec')
        with installation_lock():
            install(args)
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        print(f'Installation failed: {error}', file=sys.stderr)
        return 1
    return 0

if __name__ == '__main__':
    sys.exit(main())
