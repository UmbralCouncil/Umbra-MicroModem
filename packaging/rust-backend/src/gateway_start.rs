//! Gateway startup. Every command has fixed structure; configuration supplies only
//! validated addresses and interface names. Failures roll back through Rust cleanup.
use crate::{config::{self, StoredValues}, runtime::Runtime};
use std::{fs, path::Path, thread, time::Duration};

fn token_after<'a>(line: &'a str, token: &str) -> Option<&'a str> {
    let mut fields = line.split_whitespace();
    while let Some(field) = fields.next() {
        if field == token { return fields.next(); }
    }
    None
}

impl Runtime {
    fn ip(&self, args: &[&str]) -> Result<(), String> {
        self.run("ip", args, false, false).map(|_| ())
    }

    fn capture_interface(&self, name: &str, kind: &str) -> Result<(), String> {
        let runtime = self.root.join("runtime");
        fs::create_dir_all(&runtime).map_err(|e| e.to_string())?;
        let mtu_state = runtime.join(format!("{kind}-mtu.before"));
        if !mtu_state.exists() {
            let link = self.run("ip", &["-o", "link", "show", "dev", name], false, false)?;
            let mtu = token_after(&link, "mtu").ok_or("Could not read interface MTU")?;
            if !mtu.bytes().all(|b| b.is_ascii_digit()) { return Err("Invalid interface MTU".into()); }
            config::atomic_write(&mtu_state, format!("{mtu}\n").as_bytes()).map_err(|e| e.to_string())?;
        }
        if let Ok(managed) = self.run("nmcli", &["-g", "GENERAL.NM-MANAGED", "device", "show", name], false, false) {
            let managed = managed.trim();
            if managed == "yes" || managed == "no" {
                config::atomic_write(&runtime.join(format!("{kind}-managed.before")), format!("{managed}\n").as_bytes()).map_err(|e| e.to_string())?;
            }
            self.best_effort("nmcli", &["device", "disconnect", name]);
            self.run("nmcli", &["device", "set", name, "managed", "no"], false, false)?;
        }
        Ok(())
    }

    fn wait_for_tun(&self) -> Result<(), String> {
        for _ in 0..50 {
            if self.run("ip", &["link", "show", "dev", "mm-tun0"], false, false).is_ok() { return Ok(()); }
            thread::sleep(Duration::from_millis(200));
        }
        Err("mm-tun0 was not created; inspect Docker tunnel logs".into())
    }

    fn host_namespace(&self, mtu: &str, proxy: &str, upstream_if: &str, upstream_via: Option<&str>) -> Result<(), String> {
        self.best_effort("ip", &["netns", "del", "mm-host-ns"]);
        self.best_effort("ip", &["link", "del", "mm-host0"]);
        self.best_effort("ip", &["link", "del", "mm-host-gw0"]);
        self.ip(&["netns", "add", "mm-host-ns"])?;
        self.ip(&["link", "add", "mm-host0", "type", "veth", "peer", "name", "mm-client0"])?;
        self.ip(&["link", "set", "mm-client0", "netns", "mm-host-ns"])?;
        self.ip(&["link", "add", "mm-host-gw0", "type", "veth", "peer", "name", "mm-exit0"])?;
        self.ip(&["link", "set", "mm-exit0", "netns", "mm-host-ns"])?;
        self.ip(&["address", "add", "10.78.0.2/30", "dev", "mm-host0"])?;
        self.ip(&["address", "add", "10.78.0.6/30", "dev", "mm-host-gw0"])?;
        for name in ["mm-host0", "mm-host-gw0"] { self.ip(&["link", "set", name, "mtu", mtu, "up"])?; }
        self.ip(&["-n", "mm-host-ns", "link", "set", "lo", "up"])?;
        self.ip(&["-n", "mm-host-ns", "address", "add", "10.78.0.1/30", "dev", "mm-client0"])?;
        self.ip(&["-n", "mm-host-ns", "address", "add", "10.78.0.5/30", "dev", "mm-exit0"])?;
        for name in ["mm-client0", "mm-exit0"] { self.ip(&["-n", "mm-host-ns", "link", "set", name, "mtu", mtu, "up"])?; }
        self.run("ip", &["netns", "exec", "mm-host-ns", "sysctl", "-w", "net.ipv4.ip_forward=1"], false, false)?;
        self.ip(&["-n", "mm-host-ns", "route", "replace", "default", "via", "10.78.0.6", "dev", "mm-exit0"])?;
        for setting in ["net.ipv4.conf.mm-host-gw0.rp_filter=0", "net.ipv4.conf.mm-host-gw0.accept_local=1"] {
            self.run("sysctl", &["-w", setting], false, false)?;
        }
        self.ip(&["route", "replace", "table", "110", "default", "dev", "mm-tun0"])?;
        self.ip(&["route", "replace", "table", "111", "10.78.0.1/32", "dev", "mm-host0", "scope", "link", "src", "10.78.0.2"])?;
        self.ip(&["route", "replace", "table", "111", "default", "via", "10.78.0.1", "dev", "mm-host0", "src", "10.78.0.2"])?;
        self.ip(&["rule", "add", "priority", "10901", "iif", "mm-host-gw0", "lookup", "110"])?;
        let proxy_route = format!("{proxy}/32");
        self.best_effort("ip", &["route", "del", &proxy_route, "proto", "186"]);
        if let Some(via) = upstream_via.filter(|via| *via != proxy) {
            self.ip(&["route", "add", &proxy_route, "via", via, "dev", upstream_if, "proto", "186", "metric", "4"])?;
        } else {
            self.ip(&["route", "add", &proxy_route, "dev", upstream_if, "proto", "186", "metric", "4"])?;
        }
        self.ip(&["rule", "add", "priority", "10896", "to", proxy, "lookup", "main"])?;
        self.ip(&["rule", "add", "priority", "32765", "iif", "lo", "lookup", "111"])?;
        Ok(())
    }

    fn configure_routes(&self, values: &StoredValues, upstream_if: &str, upstream_via: Option<&str>) -> Result<(), String> {
        let downstream = &values.downstream_if;
        self.ip(&["address", "flush", "dev", downstream, "scope", "global"])?;
        self.ip(&["address", "replace", "10.77.0.1/24", "dev", downstream])?;
        self.ip(&["link", "set", "dev", downstream, "mtu", "1400"])?;
        self.ip(&["link", "set", "dev", downstream, "up"])?;
        if !values.ethernet_if.is_empty() {
            let ethernet = &values.ethernet_if;
            self.ip(&["address", "flush", "dev", ethernet, "scope", "global"])?;
            self.ip(&["address", "replace", "10.79.0.1/24", "dev", ethernet])?;
            self.ip(&["link", "set", "dev", ethernet, "mtu", "1400"])?;
            self.ip(&["link", "set", "dev", ethernet, "up"])?;
        }
        let forwarding = self.root.join("runtime/ip_forward.before");
        if !forwarding.exists() {
            let prior = self.run("sysctl", &["-n", "net.ipv4.ip_forward"], false, false)?;
            config::atomic_write(&forwarding, prior.as_bytes()).map_err(|e| e.to_string())?;
        }
        self.run("sysctl", &["-w", "net.ipv4.ip_forward=1"], false, false)?;
        for priority in ["10900", "10899", "10898", "10897", "10903", "10893", "10901", "10896"] {
            self.best_effort("ip", &["rule", "del", "priority", priority]);
        }
        self.best_effort("ip", &["rule", "del", "priority", "32765", "iif", "lo", "lookup", "111"]);
        self.clear_waydroid()?;
        for table in ["109", "110", "111"] { self.best_effort("ip", &["route", "flush", "table", table]); }
        self.ip(&["route", "replace", "table", "109", "10.77.0.0/24", "dev", downstream, "scope", "link"])?;
        if !values.ethernet_if.is_empty() {
            self.ip(&["route", "replace", "table", "109", "10.79.0.0/24", "dev", &values.ethernet_if, "scope", "link"])?;
            self.ip(&["rule", "add", "priority", "10893", "to", "10.79.0.0/24", "lookup", "main"])?;
            self.ip(&["rule", "add", "priority", "10903", "iif", &values.ethernet_if, "lookup", "109"])?;
        }
        self.ip(&["route", "replace", "table", "109", "default", "dev", "mm-tun0"])?;
        self.ip(&["rule", "add", "priority", "10897", "to", "10.77.0.0/24", "lookup", "main"])?;
        self.ip(&["rule", "add", "priority", "10900", "iif", downstream, "lookup", "109"])?;
        self.ip(&["rule", "add", "priority", "10899", "from", "10.77.0.1/32", "lookup", "109"])?;
        if self.root.join("route-waydroid").exists() && Path::new("/sys/class/net/waydroid0").exists() {
            self.best_effort("ip", &["rule", "del", "priority", "10894"]);
            self.best_effort("ip", &["rule", "del", "priority", "10902"]);
            self.ip(&["rule", "add", "priority", "10894", "to", "192.168.240.0/24", "lookup", "main"])?;
            self.ip(&["route", "replace", "table", "113", "default", "dev", "mm-tun0"])?;
            self.ip(&["route", "replace", "prohibit", "default", "metric", "32760", "table", "113"])?;
            self.ip(&["rule", "add", "priority", "10902", "iif", "waydroid0", "lookup", "113"])?;
            self.ip(&["route", "replace", "table", "109", "192.168.240.0/24", "dev", "waydroid0", "scope", "link"])?;
        }
        if values.route_host == "1" { self.host_namespace("1400", &values.socks5_addr, upstream_if, upstream_via)?; }
        Ok(())
    }

    pub fn start_gateway(&self) -> Result<String, String> {
        let values = config::load(&self.config)?.values;
        if values.socks5_addr.is_empty() || values.downstream_if.is_empty() { return Err("Configure the gateway first".into()); }
        if !self.tun_device.exists() { return Err("/dev/net/tun is unavailable".into()); }
        self.ip(&["link", "show", "dev", &values.downstream_if]).map_err(|_| format!("interface not found: {}", values.downstream_if))?;
        if !values.ethernet_if.is_empty() {
            self.ip(&["link", "show", "dev", &values.ethernet_if]).map_err(|_| format!("interface not found: {}", values.ethernet_if))?;
        }
        let route = self.run("ip", &["-4", "route", "get", &values.socks5_addr], false, false)?;
        let upstream_if = token_after(&route, "dev").ok_or("No route to the phone proxy")?.to_owned();
        let upstream_via = token_after(&route, "via").map(str::to_owned);
        if upstream_if == values.downstream_if || upstream_if == values.ethernet_if {
            return Err("The phone proxy uplink cannot also be a client interface".into());
        }
        if values.route_host == "1" && self.run("systemctl", &["is-active", "--quiet", "systemd-resolved.service"], false, false).is_err() {
            let binary = self.resolvconf.to_str().ok_or("Invalid resolver path")?;
            let version = self.run(binary, &["--version"], false, false)?;
            if !version.to_ascii_lowercase().contains("openresolv") { return Err("Routing this computer requires systemd-resolved or openresolv".into()); }
        }
        self.clear_host_dns()?;
        self.configure_docker_proxy()?;
        let started = (|| {
            self.capture_interface(&values.downstream_if, "downstream")?;
            if !values.ethernet_if.is_empty() { self.capture_interface(&values.ethernet_if, "ethernet")?; }
            self.best_effort("rfkill", &["unblock", "wifi"]);
            self.compose(&["up", "-d", "tunnel"])?;
            self.wait_for_tun()?;
            self.configure_routes(&values, &upstream_if, upstream_via.as_deref())?;
            self.install_firewall(&values)?;
            self.best_effort("ip", &["rule", "del", "priority", "10898"]);
            self.ip(&["rule", "add", "priority", "10898", "from", "172.16.0.0/12", "lookup", "109"])?;
            let downstream = self.compose(&["up", "-d", "downstream"]);
            self.best_effort("ip", &["rule", "del", "priority", "10898"]);
            downstream?;
            if values.route_host == "1" { self.configure_host_dns()?; }
            Ok::<String, String>(if values.route_host == "1" {
                "This computer is attached to Umbra MicroModem through virtual Ethernet mm-host0.\n".into()
            } else {
                format!("Umbra MicroModem is routing {} through SOCKS5 at {}:{}.\n", values.downstream_if, values.socks5_addr, values.socks5_port)
            })
        })();
        if let Err(error) = started {
            let rollback = self.stop_gateway();
            return Err(match rollback { Ok(_) => error, Err(cleanup) => format!("{error}; cleanup failed: {cleanup}") });
        }
        started
    }
}

#[cfg(test)]
mod tests {
    use super::{token_after, Runtime};
    use crate::config;
    use std::{fs, os::unix::fs::PermissionsExt};
    #[test]
    fn route_fields_are_parsed_by_label() {
        let route = "192.168.49.1 via 192.168.49.1 dev enp0s20f0u1 src 192.168.49.2";
        assert_eq!(token_after(route, "via"), Some("192.168.49.1"));
        assert_eq!(token_after(route, "dev"), Some("enp0s20f0u1"));
        assert_eq!(token_after(route, "missing"), None);
    }

    #[test]
    fn startup_and_cleanup_use_scoped_commands() {
        let dir = tempfile::tempdir().unwrap();
        let bin = dir.path().join("bin");
        fs::create_dir(&bin).unwrap();
        let log = dir.path().join("commands.log");
        let nft_script = dir.path().join("rules.nft");
        let ip = format!("#!/bin/sh\necho \"ip $*\" >> '{}'\ncase \"$*\" in\n  '-4 route get '*) echo '192.0.2.1 via 192.0.2.254 dev usb0 src 192.0.2.2';;\n  '-o link show '*) echo '3: wlan0: mtu 1500 qdisc noop';;\nesac\n", log.display());
        let nft = format!("#!/bin/sh\necho \"nft $*\" >> '{}'\nif [ \"$1\" = -f ]; then while IFS= read -r line; do echo \"$line\"; done < \"$2\" > '{}'; fi\n", log.display(), nft_script.display());
        let docker = format!("#!/bin/sh\necho \"docker $*\" >> '{}'\n", log.display());
        let systemctl = format!("#!/bin/sh\necho \"systemctl $*\" >> '{}'\n", log.display());
        let sysctl = format!("#!/bin/sh\necho \"sysctl $*\" >> '{}'\nif [ \"$1\" = -n ]; then echo 0; fi\n", log.display());
        for (name, script) in [("ip", ip), ("nft", nft), ("docker", docker), ("systemctl", systemctl), ("sysctl", sysctl)] {
            let path = bin.join(name);
            fs::write(&path, script).unwrap();
            fs::set_permissions(path, fs::Permissions::from_mode(0o755)).unwrap();
        }
        let mut runtime = Runtime::default();
        runtime.path = bin.display().to_string();
        runtime.root = dir.path().join("state");
        runtime.config = dir.path().join("config.json");
        runtime.assets = dir.path().join("assets");
        runtime.tun_device = dir.path().join("tun");
        runtime.docker_dropin_etc = dir.path().join("systemd/docker.service.d");
        runtime.docker_dropin_run = dir.path().join("run/docker.service.d");
        fs::write(&runtime.tun_device, "").unwrap();
        fs::create_dir(&runtime.assets).unwrap();
        fs::write(runtime.assets.join("compose.yml"), "services: {}\n").unwrap();
        let mut value = config::Input::default();
        value.socks5_addr = "192.0.2.1".into();
        value.downstream_if = "wlan0".into();
        value.wifi_passphrase = "password123".into();
        config::save(&runtime.config, &value).unwrap();
        config::render(&runtime.config, &runtime.root).unwrap();
        runtime.start_gateway().unwrap();
        let commands = fs::read_to_string(&log).unwrap();
        let rules = fs::read_to_string(&nft_script).unwrap();
        assert!(commands.contains("docker compose --project-name micromodem"));
        assert!(commands.contains("ip rule add priority 10898 from 172.16.0.0/12 lookup 109"));
        assert!(commands.contains("ip rule del priority 10898"));
        assert!(rules.contains("ether saddr @blocked_clients counter drop"));
        assert!(rules.contains("iifname \"wlan0\" drop"));
        let mut changed = value.clone();
        changed.downstream_if = "eth9".into();
        config::save(&runtime.config, &changed).unwrap();
        runtime.stop_gateway().unwrap();
        let commands = fs::read_to_string(&log).unwrap();
        assert!(commands.contains("docker compose --project-name micromodem"));
        assert!(commands.contains("nft delete table inet micromodem"));
        assert!(commands.contains("ip address del 10.77.0.1/24 dev wlan0"));
        assert!(!commands.contains("ip address del 10.77.0.1/24 dev eth9"));
        config::save(&runtime.config, &value).unwrap();
        config::render(&runtime.config, &runtime.root).unwrap();
        fs::write(&log, "").unwrap();
        let docker_failure = format!("#!/bin/sh\necho \"docker $*\" >> '{}'\ncase \"$*\" in *'up -d downstream'*) exit 1;; esac\n", log.display());
        fs::write(bin.join("docker"), docker_failure).unwrap();
        assert!(runtime.start_gateway().is_err());
        let rollback = fs::read_to_string(&log).unwrap();
        assert!(rollback.contains("docker compose --project-name micromodem"));
        assert!(rollback.contains("ip address del 10.77.0.1/24 dev wlan0"));
        assert!(rollback.contains("nft delete table inet micromodem"));
    }
}
