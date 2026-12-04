"""Stdlib launcher: resolve proxies before elevation or fetching the Qt runtime."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import network
import nixos_setup

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument('--cli', action='store_true')
    parser.add_argument('--flake', default='')
    parser.add_argument('--proxy', default=None)
    parser.add_argument('--no-proxy', action='store_true')
    parser.add_argument('--proxy-bypass', default='')
    args, remaining = parser.parse_known_args()
    if '--help' in remaining or '-h' in remaining:
        if args.cli:
            return subprocess.run([sys.executable, '-I', str(ROOT / 'packaging/installer/backend.py'), '--help']).returncode
        parser.print_help()
        print('Use --cli --help for installation options.')
        return 0
    if args.proxy is not None and args.no_proxy:
        raise ValueError('Choose --proxy or --no-proxy')
    mode = 'direct' if args.no_proxy else ('manual' if args.proxy is not None else 'auto')
    settings = network.resolve(mode, args.proxy or '', args.proxy_bypass)
    network.apply(settings)
    payload = (json.dumps(settings) + '\n').encode()
    if args.cli:
        if Path('/etc/NIXOS').exists():
            target, host = nixos_setup.local_flake(args.flake, exclude=ROOT)
            remaining += ['--flake', str(target) + ('#' + host if host else '')]
        command = [sys.executable, '-I', str(ROOT / 'packaging/installer/backend.py'), '--proxy-stdin', *remaining]
        if os.geteuid() != 0:
            command.insert(0, 'sudo')
        return subprocess.run(command, input=payload).returncode
    python = sys.executable
    if Path('/etc/NIXOS').exists():
        command = ['nix', '--extra-experimental-features', 'nix-command flakes']
        try:
            result = subprocess.run([*command, 'eval', '--raw', f'path:{ROOT}#setup-runtime.outPath'],
                                    text=True, capture_output=True, timeout=30)
            runtime = result.stdout.strip() if not result.returncode else ''
        except subprocess.TimeoutExpired:
            runtime = ''
        if not runtime or not (Path(runtime) / 'bin/python3').is_file():
            if any(key in settings for key in network.PROXY_KEYS):
                print('Fetching the setup runtime through the selected proxy; administrator authorization is required.', flush=True)
                result = subprocess.run(['pkexec', sys.executable, '-I', str(ROOT / 'packaging/installer/network.py'), '--bootstrap-runtime'],
                                        input=payload, stdout=subprocess.PIPE)
                if result.returncode:
                    return result.returncode
                runtime = result.stdout.decode().strip()
            else:
                result = subprocess.run([*command, 'build', f'path:{ROOT}#setup-runtime', '--no-link', '--print-out-paths'],
                                        text=True, stdout=subprocess.PIPE)
                if result.returncode:
                    return result.returncode
                runtime = result.stdout.strip()
        python = str(Path(runtime) / 'bin/python3')
    return subprocess.run([python, str(ROOT / 'packaging/installer/wizard.py'), '--network-stdin', '--flake', args.flake, *remaining],
                          input=(json.dumps({'mode': mode, 'settings': settings}) + '\n').encode()).returncode


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, OSError) as error:
        print(f'Setup could not start: {error}', file=sys.stderr)
        raise SystemExit(1)
