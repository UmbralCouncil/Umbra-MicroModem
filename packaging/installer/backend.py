#!/usr/bin/env python3
"""Shared CLI/Qt installation backend. Installs only the reviewed release payload."""
import argparse
import json
import hashlib
import os
from pathlib import Path
import pwd
import re
import shutil
import subprocess
import sys
import time
import tempfile
import threading
import fcntl
from contextlib import contextmanager
sys.path.insert(0, str(Path(__file__).resolve().parent))
import network
import nixos_setup
from transaction import FileTransaction

SOURCE = Path(__file__).resolve().parents[2]
PROGRESS_JSON = False
STARTED_AT = time.monotonic()
PROXY_SETTINGS = {}
NIXOS_WRAPPERS = Path('/var/lib/micromodem/nixos')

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
    nixos = Path('/etc/NIXOS').exists()
    if args.live and not nixos:
        raise ValueError('Live upgrades are currently supported only on NixOS')
    if not (SOURCE / 'desktop/app/dist-electron/main.cjs').is_file():
        raise ValueError('Use a built setup archive; this source checkout has no desktop payload')
    if nixos:
        install_nixos(args)
    else:
        install_fhs(args)
    progress(6, 'Installation complete')
    print('Installation complete. Sign out and back in, then launch micromodem-gui.', flush=True)

def nix_eval_json(command, *, legacy_root=None):
    result = subprocess.run(command, text=True, capture_output=True)
    impure = False
    if result.returncode and legacy_root is not None:
        legacy_module = re.escape(str(legacy_root)) + r'/micromodem-release-[0-9]+/packaging/privileged/nixos[.]nix'
        impure = bool(re.search(r"access to absolute path '" + legacy_module +
                                r"' is forbidden in pure evaluation mode", result.stderr))
        if impure:
            print('The existing MicroModem import uses an absolute path. Retrying with --impure.', flush=True)
            result = subprocess.run([*command, '--impure'], text=True, capture_output=True)
    if result.stderr:
        print(network.redact(result.stderr, PROXY_SETTINGS), file=sys.stderr, end='', flush=True)
    result.check_returncode()
    return result.stdout, impure


def write_wrapper(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.setup-', delete=False) as stream:
        staged = Path(stream.name)
        try:
            stream.write(content)
            stream.close()
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)


def gateway_running():
    return Path('/sys/class/net/mm-tun0').exists()


def configure_nixos(args, *, removing=False):
    live = not removing and (args.live or gateway_running())
    target, requested = nixos_setup.local_flake(args.flake, exclude=SOURCE)
    wrapper_root = NIXOS_WRAPPERS.resolve()
    if wrapper_root.is_relative_to(target) or target.is_relative_to(wrapper_root):
        raise ValueError('Select the original NixOS flake outside the installer wrapper directory')
    progress(2, 'Discovering NixOS hosts')
    host_output, _ = nix_eval_json(nixos_setup.host_command(target))
    hosts = nixos_setup.host_names(host_output)
    host = nixos_setup.select_host(hosts, requested)
    print(f'Selected NixOS host {host} in {target}', flush=True)

    key = hashlib.sha256(os.fsencode(target) + b'\0' + host.encode()).hexdigest()
    wrapper = wrapper_root / key
    wrapper.mkdir(parents=True, exist_ok=True, mode=0o700)
    config = wrapper / 'flake.nix'
    ref = nixos_setup.flake_ref(wrapper) + '#micromodem'
    previous = config.read_bytes() if config.exists() else None
    snapshot = None
    written = False
    try:
        if not removing:
            progress(3, 'Preparing the installer-owned NixOS configuration')
            snapshot = Path(tempfile.mkdtemp(prefix='micromodem-release-', dir=wrapper))
            for name in ('packaging', 'gateway', 'desktop', 'icons'):
                copy_tree(SOURCE / name, snapshot / name)
        generated = nixos_setup.wrapper_text(target, host, snapshot=snapshot.name if snapshot else None,
                                             user=args.user, rebuild_ref=ref)
        write_wrapper(config, generated.encode())
        written = True
        expression = ('host: host.config.services.micromodem.enable or false' if removing
                      else 'host: with host.config.services.micromodem; enable && installDesktop')
        state, impure = nix_eval_json([
            'nix', '--extra-experimental-features', 'nix-command flakes',
            'eval', '--no-write-lock-file', '--json',
            nixos_setup.flake_ref(wrapper) + '#nixosConfigurations.micromodem',
            '--apply', expression,
        ], legacy_root=target)
        if json.loads(state) is not (not removing):
            raise ValueError('The generated configuration did not ' +
                             ('disable MicroModem' if removing else 'enable the MicroModem service and desktop'))
        rebuild_flags = ['--no-write-lock-file']
        if impure:
            rebuild_flags.append('--impure')
            if snapshot is not None:
                write_wrapper(config, nixos_setup.wrapper_text(
                    target, host, snapshot=snapshot.name, user=args.user, rebuild_ref=ref, impure=True,
                ).encode())
        if not removing and (live or gateway_running()):
            capture_legacy(snapshot)
            install_live_nixos(ref, rebuild_flags)
        else:
            progress(4, 'Preparing the NixOS system build')
            progress(5, 'Building and activating the system configuration')
            run('nixos-rebuild', 'switch', '--flake', ref, *rebuild_flags)
    except Exception:
        if written:
            if previous is None:
                config.unlink()
            else:
                write_wrapper(config, previous)
        if snapshot is not None:
            shutil.rmtree(snapshot)
        raise

    for old in wrapper.glob('micromodem-release-*'):
        if old != snapshot and old.is_dir() and not old.is_symlink():
            try:
                shutil.rmtree(old)
            except OSError as error:
                print(f'Could not remove unused installer payload {old}: {error}', file=sys.stderr)
    print(f"Generated rebuild command: sudo nixos-rebuild switch --flake {ref} {' '.join(rebuild_flags)}", flush=True)
    if not removing:
        print('Use sudo micromodem-rebuild switch for future rebuilds.', flush=True)


def install_nixos(args):
    configure_nixos(args)


def capture_legacy(snapshot):
    state = Path('/var/lib/micromodem/gateway')
    env = state / '.env'
    if not gateway_running() or not env.exists() or 'WIFI_PSK_FILE=' in env.read_text():
        return
    # Carry only the trusted scripts needed to control the existing legacy session.
    dest = snapshot / 'gateway-legacy'
    dest.mkdir(mode=0o755)
    for name in ('micromodem-gateway', 'compose.yml', 'downstream'):
        source = (state / name).resolve(strict=True)
        if not source.is_relative_to('/nix/store'):
            raise ValueError('Live upgrade requires the prior gateway assets from the Nix store')
        if name == 'downstream':
            copy_tree(source, dest / name)
        else:
            shutil.copy2(source, dest / name)
    script = dest / 'micromodem-gateway'
    script.write_text('#!/bin/sh\n' + script.read_text().split('\n', 1)[1])


def check_live_activation(plan):
    allowed_units = {
        'micromodem.service', 'micromodem.socket', 'systemd-tmpfiles-resetup.service',
        'sysinit-reactivation.target', 'nixos-activation.service',
    }
    # Desktop profile changes can refresh authorization and bus configuration.
    # Restarting the system bus would disconnect network services.
    desktop_actions = {
        'stop': {'polkit.service'},
        'start': {'polkit.service'},
        'reload': {'dbus-broker.service', 'dbus.service'},
    }
    if 'would activate the configuration' not in plan:
        raise ValueError('Could not read the NixOS activation plan. The running system was left in place.')
    for line in plan.splitlines():
        if line.startswith('would restart systemd'):
            raise ValueError('Live upgrade refused because the switch would restart systemd')
        change = re.match(r'^would (stop|start|reload|restart) the following (user )?units: (.+)$', line)
        if change:
            action, user_units, units = change.groups()
            allowed = allowed_units | desktop_actions.get(action, set()) if not user_units else set()
            unexpected = set(units.split(', ')) - allowed
            if unexpected:
                raise ValueError('Live upgrade refused because the switch would affect ' + ', '.join(sorted(unexpected)))


def install_live_nixos(ref, rebuild_flags):
    progress(4, 'Building the update while the gateway runs')
    with tempfile.TemporaryDirectory(prefix='micromodem-live-') as work:
        result_link = Path(work) / 'system'
        run('nix', '--extra-experimental-features', 'nix-command flakes', 'build',
            ref.removesuffix('#micromodem') + '#nixosConfigurations.micromodem.config.system.build.toplevel',
            '--out-link', str(result_link), *rebuild_flags)
        candidate = str(result_link.resolve(strict=True))
        activation = ['--store-path', candidate]
        current = Path('/run/current-system').resolve(strict=True)
        plan = stream_command(['nixos-rebuild', 'dry-activate', *activation])
        if plan.returncode or plan.output_truncated:
            raise ValueError('Could not verify the NixOS activation plan. The running system was left in place.')
        check_live_activation(plan.stdout)
        if Path('/run/current-system').resolve(strict=True) != current:
            raise ValueError('The running NixOS generation changed during setup. Run setup again.')
        progress(5, 'Activating the update with the gateway running')
        run('nixos-rebuild', 'switch', *activation)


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
        configure_nixos(args, removing=True)
        print('Disabled MicroModem in the generated configuration. Settings and secrets are preserved.')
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
    p.add_argument('--live', action='store_true', help='NixOS: check the activation plan and upgrade while the gateway stays online')
    p.add_argument('--uninstall', action='store_true', help='Remove installed code; preserve configuration and secrets')
    p.add_argument('--flake', default='', help='Local NixOS flake directory or flake.nix, optionally followed by #HOST')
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
