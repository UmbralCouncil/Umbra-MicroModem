# Umbra MicroModem

Umbra MicroModem turns an Android phone-hosted SOCKS5 proxy into ordinary routed
Internet access for devices connected through Ethernet or a Linux-hosted Wi-Fi
access point. It is designed for TetherFuseNet over USB/RNDIS or Wi-Fi, but it
can use any reachable SOCKS5 endpoint with UDP ASSOCIATE support.

The project contains:

- an Electron/Solid desktop control center;
- safe network and proxy discovery;
- a Docker-based TUN-to-SOCKS data plane;
- DHCP and local DNS for downstream clients;
- policy routing and nftables isolation; and
- a headless bundle for servers and Raspberry Pi systems.

## How it works

```text
Android cellular data
        │
TetherFuseNet SOCKS5 (TCP + UDP ASSOCIATE)
        │ USB/RNDIS or Wi-Fi uplink
        ▼
Umbra MicroModem host ── HEV TUN ── policy routing
        │
        ├── Wi-Fi access point
        └── Ethernet handoff to a router WAN port
```

This is routed IP service, not a layer-2 bridge. Carrier NAT still applies, so
inbound port forwarding, an open NAT type, broadcast forwarding, and multicast
discovery are not guaranteed.

## Install the desktop and scoped gateway

Build the setup archive with `./build-setup-release`, extract
`dist-release/micromodem-1.0.1-setup-x86_64.tar.gz`, and run `./setup` from the
extracted directory. The Qt wizard supports NixOS and systemd-based FHS Linux;
`./setup --cli` uses the same installation backend. On NixOS, select your host
flake and use **Discover hosts**, or pass `--flake 'PATH#HOST'` in CLI mode.
Setup adds the module through a generated flake and leaves your configuration
files untouched. Use `sudo micromodem-rebuild switch` for subsequent rebuilds
that keep MicroModem installed.

The installed desktop talks to a root-owned Rust helper through
`/run/micromodem/control.sock`. Only members of the `micromodem` group can
connect. The helper stores configuration under `/etc/micromodem` and preserves
the Wi-Fi key as a derived PSK. The executable remains `micromodem-gui`, and
system service identifiers remain `micromodem` for upgrade compatibility.

See [setup instructions](packaging/installer/README.md) for prerequisites,
proxy settings, upgrades, and uninstall.

## Configure and operate the gateway

The important settings are:

- `SOCKS5_ADDR` and `SOCKS5_PORT`: the phone proxy endpoint;
- `SOCKS5_UDP_ADDR`: optional SOCKS UDP relay override. It defaults to
  `SOCKS5_ADDR` for servers that answer UDP ASSOCIATE with an unspecified
  address;
- `ROUTE_HOST=1`: transparently attaches the Umbra MicroModem host through a virtual
  Ethernet client, so applications need no individual proxy configuration;
- `DOWNSTREAM_IF`: the Ethernet or Wi-Fi adapter serving clients;
- `DOWNSTREAM_MODE`: `ethernet` or `wifi`;
- `ETHERNET_IF`: optional second Ethernet adapter for a directly connected laptop,
  even when the main output is Wi-Fi; and
- `WIFI_SSID`/`WIFI_PASSPHRASE`: required in Wi-Fi mode.
- `WIFI_CHANNEL`: selects the band automatically; use a legal 2.4 GHz channel
  such as `6`, or a non-DFS 5 GHz channel such as `36`, `40`, `44`, or `48`.

The phone-facing uplink and downstream interface must be different. In Wi-Fi
mode, NetworkManager temporarily releases the downstream adapter so `hostapd`
can control it. The adapter remains present in the kernel and is restored when
the gateway stops.

Transparent system mode creates a tiny `mm-host-ns` network namespace between
two virtual Ethernet pairs. A dedicated, low-priority policy table sends locally
generated IPv4 traffic into `mm-host0` without changing the main default route.
The namespace forwards it back through `mm-host-gw0`, where it re-enters as a
downstream flow and exits through `mm-tun0`. The SOCKS endpoint remains pinned
to the ordinary USB uplink, preventing recursion. VPN policy rules take
precedence over Umbra MicroModem's fallback, while the VPN's encrypted transport
falls back through Umbra MicroModem. This is similar to SagerNet or NekoBox
transparent routing; Umbra MicroModem itself is not the VPN provider.
While transparent mode is active, Umbra MicroModem publishes its local resolver
(`10.77.0.1` by default) through `resolvconf`. That resolver forwards to
`DNS_SERVERS` over TCP through SOCKS, avoiding both the phone-side resolver and
unreliable public UDP DNS.

Command-line operation is also available:

```sh
sudo gateway/micromodem-gateway start
gateway/micromodem-gateway status
sudo gateway/micromodem-gateway stop
```

Clients use `10.77.0.0/24` by default. Umbra MicroModem advertises a local DNS
resolver at `10.77.0.1`; that resolver forwards DNS over TCP through the same
SOCKS tunnel as client traffic. The default client/TUN MTU is 1400, DHCP
advertises it, and TCP MSS is clamped to the routed path MTU. Because SOCKS
does not carry ICMP, the tunnel locally answers echo probes by default so
legacy console network and MTU tests do not fail on an unrelated ping check.

In Wi-Fi mode, the GUI's Devices panel combines DHCP leases with the downstream
neighbor table to show known clients and whether they are currently active.
Blocking a device persists its MAC address in `gateway/blocked-clients` and
immediately denies its forwarded traffic and access to gateway services.
Unblocking takes effect immediately as well. Because MAC addresses can be
changed by a client, this is an access-control convenience rather than an
identity guarantee.

Each Wi-Fi device card also has an SSH toggle. It is off by default; enabling it
persists the device MAC in `gateway/ssh-clients` and permits that device to reach
TCP port 22 on the Umbra MicroModem host. The host must already have an SSH server
running for connections to succeed.

In Ethernet mode, clients sit behind the downstream router and are not directly
visible to Umbra MicroModem. Device naming, schedules, pausing, and blocking are
therefore managed in that router's admin page or app. Umbra MicroModem does not load
or apply its Wi-Fi MAC blocklist while operating in Ethernet mode.

## Scanner CLI

The scanner does not modify routes, DNS, interfaces, or firewall rules. It
enumerates connected and disconnected physical interfaces, probes likely phone
addresses, distinguishes SOCKS5 from HTTP CONNECT, and checks SOCKS5 UDP
ASSOCIATE.

```sh
./target/release/micromodem scan
./target/release/micromodem scan --host 192.168.49.1 --port 8228 --verbose
./target/release/micromodem scan --json > discovery.json
```

Additional candidates and ports can be supplied without recompiling:

```sh
MM_CANDIDATES=192.168.49.1:8228,192.168.42.129:1080 \
MM_PORTS=8228,8282,1080 ./target/release/micromodem scan
```

`UDP ASSOCIATE accepted` proves that the proxy implements the SOCKS5 command;
it does not prove that the carrier permits every UDP destination.

## Development

Install the JavaScript dependencies, then start the Vite and Electron
development processes:

```sh
npm install
npm run dev
```

Run the Rust scanner tests separately with `cargo test`.

To build the portable Arch/Debian GUI bundle:

```sh
./build-electron-release
```

The archive and checksum are written to `dist-release/`.

## Headless servers and Raspberry Pi

Build the architecture-independent server archive with:

```sh
nix build path:.#release
```

The resulting archive contains scripts and Compose definitions rather than a
host-architecture Rust binary. The pinned HEV tunnel image supports `amd64`,
`arm64`, `arm/v7`, `arm/v6`, `386`, and `riscv64`; the Alpine downstream image
is built locally for the target architecture. See `gateway/RELEASE.md`.

### Direct Ethernet laptop

Connect a cable between the desktop and laptop (modern Ethernet ports negotiate
without a crossover cable). Set `ETHERNET_IF` to the desktop Ethernet adapter
name in the desktop app or `gateway/.env`, keeping `DOWNSTREAM_IF` as the main
output. Start or restart the gateway. The laptop should use automatic IPv4/DHCP
and receive an address in `10.79.0.0/24`, with gateway and DNS `10.79.0.1`.
The two outputs use separate subnets. Leave `ETHERNET_IF` empty to disable this
port. If you also use Ethernet as the main output, use a different physical
adapter for the laptop.

Privileged gateway control now uses a scoped Unix socket. See [installation and authorization](packaging/privileged/README.md).

## Setup archive

Build with `./build-setup-release`, extract the generated `dist-release/*-setup-*.tar.gz`, and run `./setup` for the Qt 6 wizard. See [installer documentation](packaging/installer/README.md) and the [security review](packaging/privileged/AUDIT.md). The target machine does not need npm.
