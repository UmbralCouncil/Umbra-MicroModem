#!/bin/sh
# Produce a locked, self-contained NixOS source tree before any disk writes.
set -eu

repo=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
device=${1:?usage: prepare.sh /dev/disk/by-id/ata-... /path/to/ssh-public-key}
key=${2:?usage: prepare.sh /dev/disk/by-id/ata-... /path/to/ssh-public-key}
case "$device" in /dev/disk/by-id/ata-*) ;; *) echo 'Pass a stable SATA by-id disk path.' >&2; exit 2;; esac
[ -e "$device" ] || { echo 'Target disk is unavailable.' >&2; exit 2; }
[ -f "$key" ] || { echo 'SSH public key is unavailable.' >&2; exit 2; }

"$repo/build-setup-release"
stage=$(mktemp -d /tmp/umbra-micromodem-disk.XXXXXX)
archive="$repo/dist-release/micromodem-1.0.0-setup-$(uname -m).tar.gz"
tar -xzf "$archive" --strip-components=1 -C "$stage"
cp "$repo/packaging/image/flake.nix" "$stage/flake.nix"
cp /etc/nixos/umbra/flake.lock "$stage/flake.lock"
mkdir -p "$stage/packaging/image/modules/desktop" "$stage/packaging/image/assets"
cp "$repo/packaging/image/headless.nix" "$repo/packaging/image/home.nix" "$stage/packaging/image/"
cp "$repo/packaging/image/modules/desktop/home-niri.nix" "$stage/packaging/image/modules/desktop/"
cp "$repo/packaging/image/assets/home_wallpaper.png" "$repo/packaging/image/assets/darkmode_application_button.svg" "$stage/packaging/image/assets/"
python3 - "$stage" "$device" "$key" <<'PY'
import json
from pathlib import Path
import sys

stage, device, key_path = sys.argv[1:]
key = Path(key_path).read_text().strip()
if not key.startswith(('ssh-rsa ', 'ssh-ed25519 ', 'ecdsa-sha2-')) or '\n' in key:
    raise SystemExit('Expected one SSH public key line')
source = '''{ ... }: {
  boot.loader.grub.device = DEVICE;
  users.users.taptsecd.openssh.authorizedKeys.keys = [ KEY ];
}
'''.replace('DEVICE', json.dumps(device)).replace('KEY', json.dumps(key))
Path(stage, 'packaging/image/hardware.nix').write_text(source)
PY

echo "Building Umbra MicroModem for $device (this does not write the disk)."
nix --extra-experimental-features 'nix-command flakes' flake lock "path:$stage"
nix --extra-experimental-features 'nix-command flakes' build "path:$stage#nixosConfigurations.asus-x555la.config.system.build.toplevel" --no-link --print-out-paths
printf 'Prepared source: %s\n' "$stage"
