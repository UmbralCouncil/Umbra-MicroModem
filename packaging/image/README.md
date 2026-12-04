# Asus X555LA persistent install

`prepare.sh` builds a locked NixOS source tree for the 500 GB SATA disk and
checks the complete system closure without writing the disk. It includes the
current Umbra MicroModem release, a Niri desktop, the active Waybar layout and
style, the Umbra wallpaper, and the user's SSH public key. No private key or
saved Wi-Fi password is copied.

Run from this checkout:

```sh
./packaging/image/prepare.sh \
  /dev/disk/by-id/ata-FUJITSU_MJA2500BH_G2_K94ST9828V1H \
  ~/.ssh/id_rsa.pub
```

After the build prints its prepared source path, the privileged installer can
write only the disk with matching serial `K94ST9828V1H`:

```sh
pkexec /run/current-system/sw/bin/bash ./packaging/image/install-disk.sh \
  /dev/disk/by-id/ata-FUJITSU_MJA2500BH_G2_K94ST9828V1H \
  K94ST9828V1H \
  /tmp/umbra-micromodem-disk.YOUR-BUILD-DIRECTORY
```

The write creates a GPT with a BIOS boot partition, a 1 GiB EFI partition, and
an ext4 root partition. It installs GRUB and copies the exact locked source to
`/etc/nixos/umbra-micromodem` on the new disk. The current computer is not
rebooted.

On first boot the `taptsecd` account signs into Niri automatically. SSH accepts
only the supplied public key; password login and root SSH login are disabled.
Run `sudo passwd taptsecd` locally after the first boot to enable screen locking,
then adjust autologin and sudo policy if desired. NetworkManager can use wired
Ethernet or USB tethering immediately. Wi-Fi needs a connection configured on
the new system. MicroModem's privileged socket is installed, but gateway
routing waits for its own proxy and interface configuration.
