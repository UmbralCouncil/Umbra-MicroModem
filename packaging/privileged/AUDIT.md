# Security review

## Threat model

Protect the host from untrusted downstream Wi-Fi/Ethernet clients and keep a
compromised desktop from becoming an arbitrary root command runner. Root,
Docker administrators, and administrators who modify the installed code remain
trusted. Membership in micromodem authorizes disruptive host networking changes.
A local authorized client can still deny service by repeatedly sending requests.

## Findings addressed in source

- Root execution of an editable checkout: fixed trusted installation paths.
- Sourced user-controlled configuration: data-only JSON and privileged validation;
  generated shell input contains only validated fields and hex-encoded SSIDs.
- Password disclosure to the GUI/Docker environment: derive the WPA2 PSK, redact
  read replies, store mode 0600, mount the key as a container secret file.
- Implicit VNC access from downstream: removed unconditional TCP/5900 allowance.
- IPv6 host access through IPv4 exceptions: explicitly drop downstream IPv6 input;
  remaining input defaults to drop per downstream interface.
- General Docker access: move logs/lease reads behind fixed helper operations.
- Arbitrary service restarts: administrator allowlist and validated literal unit names.
- Hanging subprocess trees/unbounded output: process-group timeout and output-size limit.
- Partial startup: exit trap attempts cleanup on failure; rendered config is retained
  until stop so subsequent settings changes do not redirect cleanup to a new NIC.
- Missing cmp: Nix diffutils dependency; FHS preflight dependency check.
- DNS frontend assumes unavailable systemd-resolved: inspect active backend, use
  actual openresolv otherwise, and record backend for cleanup.
- Electron remote navigation/popups/permission prompts: denied in the desktop window.

## Limits and follow-up validation

- The WPA2 PSK remains a usable secret. Disk encryption is independent; base64
  provides no confidentiality. Root/Docker administrators can inspect mounted keys.
- The helper retains root networking privileges and writable /etc for DNS/config
  updates. ProtectSystem=true protects /usr and /boot, not all system configuration.
- NET_ADMIN/host networking containers have substantial host influence. Image
  compromise is a serious residual risk. The tunnel image is digest-pinned, but
  the downstream Alpine image and apk packages are not fully pinned/reproducible.
- Downstream clients share an L2 segment; AP client-to-client isolation has not been
  validated. MAC block/SSH allowlists are convenience controls, not identity proofs.
- Existing host forwarding, VPNs, policy routes, NixOS firewalls, and NetworkManager
  may interact. Test IPv4/IPv6, DNS, DHCP, SSH, reboot, failure cleanup and route leaks
  on actual supported hosts before treating the installation as validated.
- Namespace routing changes service localhost/listening behavior. It is restricted
  to explicit administrator approval; Proton VPN integration is not implemented.
- The installer trusts the archive supplied by the administrator. SHA256 detects
  accidental corruption, not authenticity. Release signatures are not implemented.
- FHS file replacements roll back on ordinary installation errors; sudden termination
  and external service/group changes may still require recovery. NixOS configuration
  edits preserve settings and restore source files on failure, but activation can
  still have side effects. See RELIABILITY.md for tested failure cases.
- Unsupported custom flake structures need manual module integration.
- No independent penetration test has been performed. This document records source
  review findings and does not claim an impenetrable or certified system.

See [runtime and installer reliability review](RELIABILITY.md) for additional
findings, regression coverage, and remaining live validation.
