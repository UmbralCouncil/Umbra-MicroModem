# Scoped helper

Use the [setup installer](../installer/README.md). The old install.sh entry point
is retired to avoid installing the obsolete /opt layout.

The systemd-owned Unix socket is root:micromodem mode 0660. Requests use one
bounded JSON line per connection. Operations and argument shapes are fixed.
Configuration is validated again inside the privileged process, not trusted
because it came from the UI. Wi-Fi keys are never returned through read-config.

Executable code and Compose assets are root-owned (or immutable Nix store
objects). The helper never executes the desktop's editable checkout. Config is
root-only /etc/micromodem/config.json; state is /var/lib/micromodem/gateway.
Python isolated mode imports only explicitly selected adjacent installed modules.

Run tests with `python3 -m unittest discover -s packaging/privileged -v` from the
repository root. Integration tests require a systemd host, spare downstream
interface, phone proxy, and administrator access; unit tests do not prove live
network isolation. See AUDIT.md for findings and remaining limits.
