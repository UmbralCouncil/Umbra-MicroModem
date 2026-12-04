"""Find local NixOS configurations and render the installer-owned wrapper flake."""
import json
from pathlib import Path
import socket
from urllib.parse import quote


def local_flake(value, *, exclude=None):
    # A literal existing path may itself contain a hash.
    path, host = value, ''
    if '#' in value and not Path(value).expanduser().exists():
        path, _, host = value.rpartition('#')
    if path:
        target = Path(path).expanduser()
        if target.name == 'flake.nix':
            target = target.parent
        if (target / 'flake.nix').is_file():
            return target.resolve(), host
        raise ValueError(f'No flake.nix found at {target}')

    system = Path('/etc/nixos')
    cwd = Path.cwd()
    for candidate in (cwd, *cwd.parents, system):
        if candidate.resolve() != exclude and (candidate / 'flake.nix').is_file():
            return candidate.resolve(), host
    candidates = sorted({path.parent.resolve() for path in system.glob('*/flake.nix') if path.is_file()})
    if len(candidates) == 1:
        return candidates[0], host
    if candidates:
        raise ValueError('Multiple local NixOS flakes found. Select a path: ' + ', '.join(map(str, candidates)))
    raise ValueError('Select a local NixOS flake directory or flake.nix file')


def flake_ref(target):
    return 'path:' + quote(str(target), safe='/')


def host_command(target):
    return ['nix', '--extra-experimental-features', 'nix-command flakes',
            'eval', '--no-write-lock-file', '--json', flake_ref(target) + '#nixosConfigurations',
            '--apply', 'builtins.attrNames']


def host_names(output):
    hosts = json.loads(output)
    if not isinstance(hosts, list) or not all(isinstance(host, str) and host for host in hosts):
        raise ValueError('Unexpected output while discovering NixOS hosts')
    if not hosts:
        raise ValueError('The flake exports no nixosConfigurations')
    return hosts


def select_host(hosts, requested):
    if requested in hosts:
        return requested
    if not requested:
        if len(hosts) == 1:
            return hosts[0]
        hostname = socket.gethostname()
        for candidate in (hostname, hostname.partition('.')[0]):
            if candidate in hosts:
                return candidate
    available = ', '.join(hosts)
    if requested:
        raise ValueError(f'Host {requested!r} is unavailable. NixOS hosts: {available}')
    raise ValueError(f'Select a host with --flake PATH#HOST. NixOS hosts: {available}')


def nix_string(value):
    return json.dumps(value, ensure_ascii=False).replace('${', '\\${')


def wrapper_text(target, host, *, snapshot=None, user=None, rebuild_ref=None, impure=False):
    if snapshot is None:
        module = '''
      { lib, ... }: lib.optionalAttrs ((original.options.services.micromodem.enable or null) != null) {
        services.micromodem.enable = lib.mkForce false;
      }
'''
    else:
        rebuild_flags = '--no-write-lock-file --impure' if impure else '--no-write-lock-file'
        module = f'''
      {{ lib, pkgs, ... }}: {{
        # Replace previous MicroModem package modules while retaining host settings.
        disabledModules = builtins.filter
          (path: builtins.match ".*/packaging/privileged/nixos[.]nix" path != null)
          (original.options.services.micromodem.enable.declarations or []);
        imports = [ ./{snapshot}/packaging/privileged/nixos.nix ];
        environment.systemPackages = [
          (pkgs.writeShellScriptBin "micromodem-rebuild" ''
            exec nixos-rebuild "$@" --flake {rebuild_ref} {rebuild_flags}
          '')
        ];
        services.micromodem = {{
          enable = lib.mkOverride 1100 true;
          installDesktop = lib.mkOverride 1100 true;
          users = lib.mkOverride 1100 [ {nix_string(user)} ];
        }};
      }}
'''
    return f'''{{
  inputs.base.url = {nix_string(flake_ref(target))};
  outputs = {{ self, base }}:
    let original = base.nixosConfigurations.{nix_string(host)};
    in {{
      nixosConfigurations.micromodem = original.extendModules {{
        modules = [ ({module}        ) ];
      }};
    }};
}}
'''
