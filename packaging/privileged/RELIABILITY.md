# Runtime and installer reliability review

Reviewed 2026-12-03. This is a source/package review with targeted regression
tests. It does not certify that every possible runtime failure is eliminated.
The reviewed changes are staged for installation; live routing was deliberately
left unchanged while the user's connection was needed.

## Fixed findings

| Area | Failure | Source correction and evidence |
| --- | --- | --- |
| Docker build sandbox | Docker tried to create `/root/.docker` while ProtectHome made `/root` read-only. | HOME and DOCKER_CONFIG now point to private `/var/lib/micromodem` state; subprocess write regression and packaged smoke check. |
| DNS dependency selection | systemd's resolvconf compatibility program shadowed openresolv even though openresolv was installed. | Nix pins the actual openresolv executable and puts it first in PATH; explicit resolver override regression and packaged version check. |
| Compose status | Status tried to interpolate a missing secret-file variable before starting. | Status queries fixed-name containers directly, independently of config/secrets; regression starts with no config or secret. |
| Nix upgrades | Store-path-dependent Compose project names left orphaned containers and could collide on the next start. | Stable Compose project name and label-checked cleanup of the two fixed-name legacy containers. |
| Diagnostics | Generic errors hid actionable startup failures; long output could omit the final error. | Retain output tail and surface known gateway diagnostic lines while keeping detailed journal output. |
| Timeouts | Killing a hung start could skip shell cleanup and leave partial routes/containers. | Kill process group, then attempt bounded stop cleanup; timeout regression. |
| Socket framing | Slow fragments could prolong the per-read timeout indefinitely. | One absolute request deadline and a bounded message size; slow-fragment and real-socket tests. |
| Subprocess supervision | DHCP could remain up after DNS or hostapd failed, making the container appear usable. | Supervise all downstream children and stop the process tree if any exits; DNS and AP failure regressions. |
| Workload discovery | Unsupported services appeared as choices, failures could look like an empty list, and discovery became stale. | Return only approved/routable running services and removable saved routes; automatic UI refresh with visible errors. |
| Waydroid route | Waydroid's existing interface route was not reachable from the workload picker. | Show the running Waydroid container with `waydroid0` automatically; use the fixed interface route without restarting the container. A saved route stays removable if Waydroid stops. |
| Docker build DNS bootstrap | The host resolver switched to Umbra MicroModem DNS before the downstream image existed, so BuildKit could not resolve Docker Hub. A stale openresolv key could survive an interrupted run. | Remove a stale Umbra MicroModem resolver entry before build and switch host DNS only after the downstream container starts. |
| Legacy resolver key | The old per-user gateway writes `mm-host0.micromodem`, while the scoped helper tried to delete `mm-host0`. The old exclusive resolver entry remained and BuildKit could only query the absent downstream DNS server. | Use the legacy key for the scoped gateway and remove both known keys during cleanup. Check the key against the installed legacy script. |
| BuildKit token proxy | BuildKit's registry authorization request still attempted direct DNS even though the Docker daemon proxy was set. | Pass the validated HTTP/HTTPS proxy to the Compose client process as well as its build arguments. An isolated BuildKit registry query through that proxy succeeded. |
| Downstream package fetch | Alpine package downloads timed out from Docker's default build bridge, which cannot reliably reach the phone proxy. | Use host networking for the trusted downstream image build. The complete image build passed in cache-only mode with the phone proxy; no running container was changed. |
| Service-route cleanup | Removing approval hid existing routes; removing a stopped service's route restarted it. | Enumerate managed drop-ins independently and remove stopped routes without starting the service; regression. |
| Route rollback | A failed service restart could lose the previous route drop-in. | Restore the previous drop-in on failure; regression. |
| Namespace reuse | Requiring a space after a namespace name missed valid `ip netns list` output. | Match the exact first field, with or without namespace ID suffix. |
| Device SSH | Runtime SSH updates omitted the optional second Ethernet interface. | Apply the same validated per-device rule to both configured client interfaces. |
| Configuration loading | A helper/config error silently replaced the form with defaults, risking accidental overwrite. | Surface the error and leave configuration unavailable until it can be read. |
| NixOS updates | Updating regenerated the entire fragment and reset authorization/service policy. | Replace the managed source import while retaining existing settings; preservation regression. |
| FHS updates | A failed copy/activation could leave mixed code and obsolete files. | Stage and atomically replace installer-owned trees/files, restore them on Python exceptions, and restore previous control-service activity; filesystem transaction tests. |
| Concurrent installers | CLI and GUI could modify the same installation concurrently. | Shared root backend lock with no symlink following; concurrency regression. |
| Live preflight | Truncated output could hide units beyond the inspection limit. | Refuse live activation if output is truncated; regression. |
| Artifact publication | Replacing an archive in place could expose a partial file, and checksums contained a local absolute path. | Publish through an atomic rename and use a portable basename in the checksum. |
| Release flake | Development outputs referenced files absent from the setup archive. | Ship a dedicated setup-runtime/module flake, with a packaged runtime check. |
| Qt entry point | Missing tryLock timeout and a boolean named done broke startup and closing. | Explicit tryLock(0), non-conflicting completion flag, real entry-point and close regressions. |
| Proxies | Elevation dropped proxy settings and daemon downloads could bypass the selected proxy. | Explicit stdin transport, validated settings, redaction, proxy-aware runtime bootstrap, and privileged local-store fetching; launcher, environment and Qt tests. |
| Wi-Fi bands | Selecting an inconsistent band/channel could fail late or use an unintended mode. | Typed band setting, matched channel lists and backend/entrypoint validation; migration tests. |

## Remaining validation and design limits

- Live start/stop, DNS/DHCP, Wi-Fi radio operation on both bands, policy routing,
  interface restoration, and route-leak behavior need a deliberate test window.
  Unit tests and Compose parsing do not replace those tests.
- Supported systemd services still need administrator approval. Moving a service
  into a network namespace changes localhost/listening semantics. Waydroid has
  built-in interface routing and appears only while its container service and
  `waydroid0` are present, or when a saved route needs removal. Protocol-specific
  VPN integration remains deferred.
- Host firewalls such as UFW/firewalld can need additional integration on FHS
  hosts. Installation support does not imply every firewall policy is compatible.
- The downstream image is built from Alpine/APK inputs that are not fully pinned.
  Internet outages, registry limits, unsupported adapters/regulatory channels,
  DFS delays, and external DNS/proxy failures remain possible.
- The Docker bootstrap path assumes a usable HTTP proxy at its configured
  endpoint. A SOCKS-only phone endpoint may require separate HTTP build/pull
  configuration; installer proxy settings do not configure Docker globally.
- The root helper remains a Python RPC service calling shell networking code.
  A tested Rust library shared by the helper/CLI is the proposed next architecture,
  not part of this patch. Trusted kernel tools and host-network containers retain
  significant influence over the host.
- FHS rollback handles ordinary Python/command failures, not sudden power loss or
  SIGKILL across all replacement operations. Group grants and Docker activation
  may remain after a failed installation. Backups may need manual recovery after
  interruption. NixOS source rollback cannot undo every activation side effect.
- The installer supports a documented literal NixOS flake layout. More customized
  module composition can require manual integration. Shell command outputs and
  third-party tool behavior can change with future package updates.
- A WPA2 PSK is still a usable network secret. Root and Docker administrators can
  access it; root-owned storage and redaction are not encryption at rest.
- No reboot, network reset or package activation was performed for this review.
