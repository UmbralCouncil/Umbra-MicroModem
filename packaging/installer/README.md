# Umbra MicroModem Setup

Extract the setup archive and run `./setup` as your desktop user. This opens the
Qt 6 wizard. FHS systems need Python 3 and PySide6 installed; NixOS obtains its
Qt runtime from the archive's locked Nix input. Administrator authentication is
requested for the installation backend only.

CLI alternative:

```
./setup --cli --user YOUR_LOGIN
# NixOS, select the local configuration explicitly:
./setup --cli --user YOUR_LOGIN --flake /etc/nixos/umbra#umbra-migration
```

NixOS writes a root-owned versioned source snapshot and a `micromodem.nix`
fragment alongside the selected flake, backs up modified files, imports the
fragment into the selected host, and runs nixos-rebuild. The desktop command
appears in `/run/current-system/sw/bin/micromodem-gui`. The automated edit
supports a literal `nixosConfigurations.HOST` with a literal modules list;
other configurations require manually importing the generated module. Review
configuration backups after a failed rebuild. Re-running setup creates a new
snapshot and preserves `/etc/micromodem/config.json`.

FHS installation currently requires systemd, Docker/Compose, Python 3,
iproute2, nftables, diffutils (`cmp`), coreutils, and NetworkManager or suitable
manual interface management. It uses `/usr/local/bin/micromodem-gui`,
`/usr/local/lib/micromodem`, `/usr/local/libexec/micromodem`, and
`/usr/share/micromodem/gateway`. No npm commands are required on the target.
The privileged control socket runs the bundled Rust helper; Python is used by
the setup wizard and installer only.

Configuration is root-only `/etc/micromodem/config.json`; mutable gateway state
is in `/var/lib/micromodem/gateway`. Save settings in the app after installation.
Supported settings in the prior root-owned state .env are migrated on first service start without shell execution. An empty password field retains the saved Wi-Fi key. Changing SSID requires
re-entering the passphrase. The stored WPA2 PSK can itself authenticate to the
network: it remains a secret, even though the original passphrase is discarded.
The app never reads the stored PSK back. Docker administrators and root can
still access it. This is filesystem protection, not encryption at rest.

The socket is `/run/micromodem/control.sock`, root:micromodem mode 0660.
Authorized users may change host networking. They are not added to the Docker
group. Sign out and back in after initial installation. Start the desktop from
your app menu or run `micromodem-gui`.

For host-wide DNS routing, enable systemd-resolved or provide working openresolv.
Umbra MicroModem does not replace your DNS service automatically. Failed startup
attempts run gateway cleanup; inspect `journalctl -u micromodem.service` for details.

Build the archive from a checkout with locked npm dependencies installed using
`./build-setup-release`. Build inputs include the Nix lock, npm lock, Rust lock,
and local Electron runtime. Archive metadata is normalized; a byte-identical
cross-machine build is not yet guaranteed. The archive contains no `.env`,
passwords, runtime state, Git data, or node_modules.

Uninstall: stop the gateway in the app first. On NixOS remove the generated
module import and rebuild, then remove unused snapshots when no longer needed.
On FHS disable the micromodem socket and service, remove its units and installed
files, and reload systemd. Remove users from the micromodem group. Configuration
and state should be deleted only if explicitly desired. An automated uninstall is available below. FHS file replacements roll back on ordinary errors; power-loss recovery and external service changes remain separate concerns.

## Workload routing

The dropdown below “Route this computer” fetches running systemd services.
Only approved, supported services appear. Services
need an administrator allowlist before the desktop may restart them into the
Umbra MicroModem namespace. On NixOS set `services.micromodem.routedServices = [
"example.service" ];`; on FHS put the equivalent JSON array in the root-owned
`/etc/micromodem/route-services.json`.

Service routing uses a separate network namespace and restarts the selected
service. It changes that service's network identity and localhost access, so
approve only compatible services. Runtime drop-ins disappear on reboot; disable
a route before stopping or restarting the gateway. The helper refuses those
operations while approved services are still routed. It is not a VPN kill switch
or a guarantee that privileged processes cannot escape the namespace.

Unsupported VPN control daemons, including Proton VPN, are excluded from the routing selector: moving a VPN controller into a foreign namespace can break its
routing and kill-switch semantics. A verified Proton-specific adapter is still
needed. Steam Proton is unrelated to this integration.

Setup also supports `./setup --cli --user YOUR_LOGIN --uninstall` (supply
`--flake` on NixOS), or select Uninstall in the wizard. Stop the gateway and
remove workload routes first. Uninstall preserves secrets, runtime state,
Docker, and FHS group membership. Remove group membership explicitly if desired.
NixOS source snapshots remain for rollback. FHS installation requires stopping
an active gateway before an upgrade; code and unit files are restored after ordinary installation errors.

NixOS live upgrade: `./setup --cli --user YOUR_LOGIN --flake /etc/nixos/umbra#umbra-migration --live`
preserves the running tunnel and existing routes. It retains trusted legacy
control assets for that session and refuses activation if the dry-activation
plan changes units outside the helper and activation bookkeeping. New gateway
network/security behavior takes effect at the next deliberately requested
restart, which will interrupt routing. The helper/desktop update itself does
not restart containers or network services. A zero-interruption outcome still
needs verification on the actual host; do not bypass a refused activation plan.

## Setup progress

CLI mode prints the current installation stage and elapsed time, streams build
and service output immediately, and emits a heartbeat every ten seconds while
a command is silent. These are stage milestones, not estimated download/build
percentages.

The Qt wizard shows completed stages, the current task, elapsed time, a working
indicator, and live logs. Its NixOS “Keep the running gateway online” toggle
passes `--live` to the same backend and defaults on when a tunnel is detected.
It is disabled for uninstall and non-NixOS installations. Only one setup wizard
can run per user at a time. Closing duplicate idle wizards does not stop the
gateway; an active installation backend should not be killed mid-update.

## Installer proxy

The wizard has a Download connection page with Automatic, Manual proxy, and
Direct connection modes. Automatic mode inherits standard HTTP/HTTPS/ALL_PROXY
variables (including lowercase variants), or reads the gateway's SOCKS endpoint
when the socket is accessible. Manual mode accepts HTTP, HTTPS, SOCKS5 and
SOCKS5H URLs, plus a bypass-host list. Proxy settings are for setup only.

CLI examples:

```
./setup --cli --user YOUR_LOGIN --proxy http://192.168.49.1:8228
./setup --cli --user YOUR_LOGIN --proxy socks5h://192.168.49.1:8228
./setup --cli --user YOUR_LOGIN --no-proxy
# Bootstrap the Qt runtime through a proxy, then open the wizard:
./setup --proxy http://192.168.49.1:8228
```

The launcher resolves settings before elevation. It sends them through stdin
rather than relying on sudo/pkexec preserving the environment. The GUI does not
put proxy credentials in backend command arguments, and backend output redacts
the selected proxy URL. No proxy settings are written to the Nix store or saved
in the project. CLI URL arguments can appear in shell history; use inherited
proxy environment variables or the GUI for authenticated proxies.

For NixOS downloads the privileged installer uses Nix's [local store](https://nix.dev/manual/nix/2.28/store/types/local-store)
with its own proxy environment, avoiding a Nix-daemon restart. If the Qt runtime
is not cached, proxy-assisted bootstrap may request administrator authentication
before the wizard opens. It does not alter system DNS, routing, or the gateway.

## Wi-Fi band

Wi-Fi configuration offers 2.4 GHz and 5 GHz bands with matching channel lists.
Changing band chooses channel 6 or 36 respectively. Save and deliberately
restart the gateway to apply the change. Actual availability depends on the
radio and country/regulatory settings; DFS channels can take longer to start.
Existing configurations infer the band from their channel when migrated.

## Reliability checks

See `packaging/privileged/RELIABILITY.md` for the source review and remaining
validation. `nix flake check` includes a packaged helper smoke test: isolated
imports, the real openresolv path, writable Docker state outside /root, and
Compose validation with the generated Wi-Fi secret. These checks do not start
containers or alter host routes. CLI and GUI updates share a backend lock.
