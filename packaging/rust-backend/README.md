# Rust backend migration

The source installer definitions now select this Rust helper. The currently
installed service has **not** been switched. Keep the existing gateway online
until a planned live switch and hardware validation.

## Implemented

- [x] Fixed JSON RPC vocabulary, bounded request framing, deadline, and peer credentials
- [x] Root-owned configuration, WPA2 PSK derivation, redaction, and legacy data migration
- [x] Privileged subprocess timeouts and bounded diagnostics
- [x] Running service discovery, administrator policy, managed route rollback, and Waydroid control
- [x] Read-only gateway status in Rust
- [x] Docker proxy configuration and Compose client proxy environment in Rust
- [x] Device block/SSH policy and service network setup in Rust
- [x] Rust cleanup routine for Docker, DNS, network namespaces, policy routes, firewall rules, and interface state (staged; not wired into the live service)
- [x] Rust gateway startup with scoped interface, routing, firewall, and Docker commands
- [x] Isolated startup and failed downstream startup rollback tests
- [x] Stop/restart cleanup reads the running gateway state, including after new interface settings are saved
- [x] NixOS helper and FHS static binary built from the setup archive; archive checksum verified
- [x] Nix and static Linux builds with a pinned Cargo lockfile

## Remaining before activation

- [ ] Verify host routing, DNS, Wi-Fi/Ethernet output, Waydroid, and failure recovery on a real host
- [ ] Compare all helper replies with the prior implementation and audit migration edge cases
- [ ] Activate at a planned connection maintenance window without rebooting

Run `nix develop . --command cargo test --manifest-path packaging/rust-backend/Cargo.toml`
from the repository root. The installed service still uses the Python helper.
