#!/usr/bin/env bash
# Writes only the explicitly identified target disk. Run through pkexec after
# prepare.sh has built and validated the NixOS closure.
set -euo pipefail
export PATH=/run/current-system/sw/bin:/run/wrappers/bin

device=${1:?usage: install-disk.sh /dev/disk/by-id/ata-... EXPECTED_SERIAL PREPARED_SOURCE}
expected_serial=${2:?expected disk serial required}
source_tree=${3:?prepared source directory required}
[[ $EUID -eq 0 ]] || { echo 'Run this script with pkexec.' >&2; exit 2; }
[[ $device == /dev/disk/by-id/ata-* && -L $device ]] || { echo 'Use a SATA by-id disk symlink.' >&2; exit 2; }
disk=$(readlink -f -- "$device")
[[ $(lsblk -dn -o TYPE "$disk") == disk ]] || { echo 'Target is not a whole disk.' >&2; exit 2; }
[[ $(lsblk -dn -o SERIAL "$disk" | tr -d '[:space:]') == "$expected_serial" ]] || { echo 'Disk serial changed; refusing to write.' >&2; exit 2; }
[[ $disk != /dev/nvme* ]] || { echo 'The internal NVMe drive is excluded.' >&2; exit 2; }
[[ -f $source_tree/flake.nix && -f $source_tree/flake.lock && -f $source_tree/packaging/image/hardware.nix ]] || { echo 'Prepared image source is incomplete.' >&2; exit 2; }
[[ -x $source_tree/packaging/rust-backend/bin/micromodem-helper-rs ]] || { echo 'Rust helper is missing from source.' >&2; exit 2; }
if lsblk -nr -o MOUNTPOINTS "$disk" | grep -q '[^[:space:]]'; then
  echo 'Target disk or one of its partitions is mounted.' >&2
  exit 2
fi

echo "Installing Umbra MicroModem on $device ($expected_serial)."
echo 'Partitioning: 2 MiB BIOS boot, 1 GiB EFI, remaining space ext4 root.'
sfdisk --wipe always --wipe-partitions always "$disk" <<'PARTITIONS'
label: gpt
unit: sectors

start=2048,size=4096,type=21686148-6449-6E6F-744E-656564454649,name="BIOS boot"
size=2097152,type=C12A7328-F81F-11D2-BA4B-00A0C93EC93B,name="EFI system"
type=0FC63DAF-8483-4772-8E79-3D69D8477DE4,name="Umbra root"
PARTITIONS
udevadm settle
efi=${device}-part2
root=${device}-part3
[[ -b $efi && -b $root ]] || { echo 'Partition devices did not appear.' >&2; exit 1; }
mkfs.vfat -F 32 -n UMBRA_EFI "$efi"
mkfs.ext4 -F -L UMBRA_ROOT "$root"

mount_dir=/mnt/umbra-micromodem-install
mkdir -p "$mount_dir"
cleanup_mounts() {
  if mountpoint -q "$mount_dir/boot"; then umount "$mount_dir/boot"; fi
  if mountpoint -q "$mount_dir"; then umount "$mount_dir"; fi
}
trap cleanup_mounts EXIT
mount "$root" "$mount_dir"
mkdir -p "$mount_dir/boot" "$mount_dir/etc/nixos"
mount "$efi" "$mount_dir/boot"
cp -a "$source_tree" "$mount_dir/etc/nixos/umbra-micromodem"
chown -R root:root "$mount_dir/etc/nixos/umbra-micromodem"
nixos-install --root "$mount_dir" --flake "path:$mount_dir/etc/nixos/umbra-micromodem#asus-x555la" --no-root-passwd
sync
cleanup_mounts
trap - EXIT
echo 'Umbra MicroModem installed. The current computer was not rebooted.'
