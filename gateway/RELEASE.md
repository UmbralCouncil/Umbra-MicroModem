# Umbra MicroModem headless server

This bundle runs the Umbra MicroModem data plane without the desktop GUI or a Rust/Nix
installation. It supports ordinary x86 Linux servers and Raspberry Pi systems.

## Requirements

- Linux with `/dev/net/tun`
- Docker Engine
- Docker Compose v2 (`docker compose`) or the standalone `docker-compose`
- `iproute2`, `nftables`, and standard `sysctl` tools
- root access for network configuration
- an `nl80211` AP-capable adapter when using Wi-Fi mode

Arch Linux:

```sh
sudo pacman -S --needed docker docker-compose iproute2 nftables networkmanager-openvpn
sudo systemctl enable --now docker.service
```

Debian/Ubuntu:

```sh
sudo apt update
sudo apt install docker.io docker-compose iproute2 nftables network-manager-openvpn
sudo systemctl enable --now docker.service
```

Umbra MicroModem accepts Debian's `docker-compose` command as well as the newer
`docker compose` plugin.

## Start

```sh
cp gateway/.env.example gateway/.env
# Edit the phone proxy and downstream interface settings.
./micromodem start
./micromodem status
```

Stop Umbra MicroModem and remove its containers and network policy with:

```sh
./micromodem stop
```

The pinned HEV tunnel image supports `amd64`, `arm64`, `arm/v7`, `arm/v6`,
`386`, and `riscv64`. The downstream Alpine image is built locally for the
machine's native architecture. Umbra MicroModem uses host networking because an
ordinary Docker bridge cannot expose a physical Wi-Fi adapter as an access
point.
