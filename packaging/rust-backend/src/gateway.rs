//! Network operations moved out of the legacy shell gateway, one path at a time.
use crate::{config, runtime::Runtime};
use std::fs;
use std::io::Write;
use std::os::unix::fs::PermissionsExt;
use std::path::Path;
use std::net::Ipv4Addr;

struct RunningSettings {
    proxy: String,
    downstream: String,
    ethernet: String,
    downstream_addr: String,
    ethernet_addr: String,
}

fn running_settings(data: &str) -> Result<RunningSettings, String> {
    let mut values = std::collections::HashMap::new();
    for line in data.lines() {
        if line.trim().is_empty() { continue; }
        let parts = shell_words::split(line).map_err(|_| "Invalid running gateway state")?;
        if parts.len() != 1 { return Err("Invalid running gateway state".into()); }
        let (key, value) = parts[0].split_once('=').ok_or("Invalid running gateway state")?;
        if !["SOCKS5_ADDR", "DOWNSTREAM_IF", "ETHERNET_IF", "DOWNSTREAM_ADDR", "ETHERNET_ADDR"].contains(&key) { continue; }
        values.insert(key.to_owned(), value.to_owned());
    }
    let proxy = values.remove("SOCKS5_ADDR").ok_or("Running gateway proxy is missing")?;
    proxy.parse::<Ipv4Addr>().map_err(|_| "Invalid running gateway proxy")?;
    let downstream = values.remove("DOWNSTREAM_IF").ok_or("Running gateway interface is missing")?;
    let ethernet = values.remove("ETHERNET_IF").unwrap_or_default();
    let valid_interface = |name: &str| name.len() <= 15 && !name.is_empty()
        && name.bytes().all(|b| b.is_ascii_alphanumeric() || b"_.:-".contains(&b));
    if !valid_interface(&downstream) || (!ethernet.is_empty() && !valid_interface(&ethernet)) {
        return Err("Invalid running gateway interface".into());
    }
    let downstream_addr = values.remove("DOWNSTREAM_ADDR").unwrap_or_else(|| "10.77.0.1/24".into());
    let ethernet_addr = values.remove("ETHERNET_ADDR").unwrap_or_else(|| "10.79.0.1/24".into());
    for address in [&downstream_addr, &ethernet_addr] {
        let (ip, prefix) = address.split_once('/').ok_or("Invalid running gateway address")?;
        ip.parse::<Ipv4Addr>().map_err(|_| "Invalid running gateway address")?;
        if !prefix.parse::<u8>().is_ok_and(|value| value <= 32) { return Err("Invalid running gateway address".into()); }
    }
    Ok(RunningSettings { proxy, downstream, ethernet, downstream_addr, ethernet_addr })
}

impl Runtime {
    pub(crate) fn best_effort(&self, program: &str, args: &[&str]) {
        let _ = self.run(program, args, false, true);
    }

    pub(crate) fn remove_tagged_rules(&self, chain: &str, tags: &[&str]) {
        let Ok(rules) = self.run("nft", &["-a", "list", "chain", "inet", "nixos-fw", chain], false, true) else { return; };
        for line in rules.lines() {
            if !tags.iter().any(|tag| line.contains(&format!("comment \"{tag}\""))) { continue; }
            if let Some(handle) = line.split_whitespace().last().filter(|value| !value.is_empty() && value.bytes().all(|b| b.is_ascii_digit())) {
                self.best_effort("nft", &["delete", "rule", "inet", "nixos-fw", chain, "handle", handle]);
            }
        }
    }

    fn restore_interface(&self, name: &str, address: &str, mtu_file: &str, managed_file: &str) {
        self.best_effort("ip", &["address", "del", address, "dev", name]);
        let mtu = self.root.join("runtime").join(mtu_file);
        if let Ok(value) = fs::read_to_string(&mtu) {
            let value = value.trim();
            if !value.is_empty() && value.bytes().all(|b| b.is_ascii_digit()) {
                self.best_effort("ip", &["link", "set", "dev", name, "mtu", value]);
            }
            let _ = fs::remove_file(mtu);
        }
        let managed = self.root.join("runtime").join(managed_file);
        if let Ok(value) = fs::read_to_string(&managed) {
            let value = value.trim();
            if value == "yes" || value == "no" {
                self.best_effort("nmcli", &["device", "set", name, "managed", value]);
            }
            let _ = fs::remove_file(managed);
        }
    }

    /// Idempotent cleanup for both a normal stop and a partially failed start.
    pub fn stop_gateway(&self) -> Result<String, String> {
        let state = running_settings(&fs::read_to_string(self.root.join(".env")).map_err(|e| e.to_string())?)?;
        self.clear_host_dns()?;
        if !state.proxy.is_empty() {
            let route = format!("{}/32", state.proxy);
            self.best_effort("ip", &["route", "del", &route, "proto", "186"]);
        }
        for priority in ["10901", "10896", "10894", "10902", "10904", "10900", "10899", "10898", "10897", "10903", "10893"] {
            self.best_effort("ip", &["rule", "del", "priority", priority]);
        }
        self.best_effort("ip", &["rule", "del", "priority", "32765", "iif", "lo", "lookup", "111"]);
        self.clear_waydroid()?;
        for table in ["113", "112", "109", "110", "111"] {
            self.best_effort("ip", &["route", "flush", "table", table]);
        }
        self.best_effort("ip", &["netns", "del", "mm-services"]);
        self.best_effort("ip", &["link", "del", "mm-svc0"]);
        self.best_effort("ip", &["netns", "del", "mm-host-ns"]);
        self.best_effort("ip", &["link", "del", "mm-host0"]);
        self.best_effort("ip", &["link", "del", "mm-host-gw0"]);
        self.remove_tagged_rules("input-allow", &["micromodem-services", "micromodem-dhcp", "micromodem-dns", "micromodem-ssh"]);
        self.remove_tagged_rules("rpfilter-allow", &["micromodem-rpfilter"]);
        let _ = self.compose(&["down"]);
        for component in ["tunnel", "downstream"] {
            let name = format!("micromodem-{component}");
            let label = self.run("docker", &["inspect", "--format", "{{index .Config.Labels \"com.docker.compose.service\"}}", &name], false, true);
            if label.as_deref().is_ok_and(|value| value.trim() == component) {
                self.best_effort("docker", &["rm", "-f", &name]);
            }
        }
        self.best_effort("nft", &["delete", "table", "inet", "micromodem"]);
        self.restore_interface(&state.downstream, &state.downstream_addr, "downstream-mtu.before", "downstream-managed.before");
        if !state.ethernet.is_empty() {
            self.restore_interface(&state.ethernet, &state.ethernet_addr, "ethernet-mtu.before", "ethernet-managed.before");
        }
        let forwarding = self.root.join("runtime/ip_forward.before");
        if let Ok(value) = fs::read_to_string(&forwarding) {
            let value = value.trim();
            if value == "0" || value == "1" {
                self.best_effort("sysctl", &["-w", &format!("net.ipv4.ip_forward={value}")]);
            }
            let _ = fs::remove_file(forwarding);
        }
        Ok("Umbra MicroModem gateway stopped and its network policy was removed.\n".into())
    }

    pub(crate) fn nft_batch(&self, script: &str) -> Result<String, String> {
        let dir = self.root.join("runtime");
        fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
        let mut file = tempfile::NamedTempFile::new_in(dir).map_err(|e| e.to_string())?;
        file.write_all(script.as_bytes()).map_err(|e| e.to_string())?;
        let path = file.path().to_str().ok_or("Invalid nft script path")?;
        self.run("nft", &["-f", path], false, false)
    }
    fn proxy_environment(&self) -> Result<Vec<(&'static str, String)>, String> {
        let config = config::load(&self.config)?;
        let proxy = format!("http://{}:{}", config.values.socks5_addr, config.values.socks5_port);
        let socks = format!("socks5h://{}:{}", config.values.socks5_addr, config.values.socks5_port);
        let bypass = format!("localhost,127.0.0.1,::1,{}", config.values.socks5_addr);
        Ok(vec![
            ("HTTP_PROXY", proxy.clone()), ("HTTPS_PROXY", proxy.clone()),
            ("http_proxy", proxy.clone()), ("https_proxy", proxy.clone()),
            ("ALL_PROXY", socks.clone()), ("all_proxy", socks.clone()),
            ("NO_PROXY", bypass.clone()), ("no_proxy", bypass),
            ("BUILD_HTTP_PROXY", proxy.clone()), ("BUILD_HTTPS_PROXY", proxy),
            ("BUILD_ALL_PROXY", socks),
        ])
    }

    pub fn compose(&self, args: &[&str]) -> Result<String, String> {
        let env = self.proxy_environment()?;
        let file = self.assets.join("compose.yml");
        let env_file = self.root.join(".env");
        let file = file.to_str().ok_or("Invalid Compose asset path")?;
        let env_file = env_file.to_str().ok_or("Invalid Compose state path")?;
        let mut options = vec!["compose", "--project-name", "micromodem", "--env-file", env_file, "-f", file];
        options.extend_from_slice(args);
        if self.run_with_env("docker", &["compose", "version"], false, false, &env).is_ok() {
            self.run_with_env("docker", &options, false, false, &env)
        } else {
            let fallback = options[1..].to_vec();
            // Standalone Docker Compose supports the same fixed arguments.
            self.run_with_env("docker-compose", &fallback, false, false, &env)
        }
    }

    pub fn configure_docker_proxy(&self) -> Result<String, String> {
        let config = config::load(&self.config)?;
        if config.values.socks5_addr.is_empty() { return Err("Set the phone proxy address first".into()); }
        let proxy = format!("http://{}:{}", config.values.socks5_addr, config.values.socks5_port);
        let data = format!("[Service]\nEnvironment=\"HTTP_PROXY={proxy}\"\nEnvironment=\"HTTPS_PROXY={proxy}\"\nEnvironment=\"NO_PROXY=localhost,127.0.0.1,::1,{}\"\n", config.values.socks5_addr);
        let directory = if fs::create_dir_all(&self.docker_dropin_etc).is_ok() {
            let probe = self.docker_dropin_etc.join(".micromodem-write-test");
            if config::atomic_write(&probe, b"").is_ok() {
                let _ = fs::remove_file(probe);
                &self.docker_dropin_etc
            } else { &self.docker_dropin_run }
        } else { &self.docker_dropin_run };
        fs::create_dir_all(directory).map_err(|e| e.to_string())?;
        let dropin = directory.join("micromodem-proxy.conf");
        if fs::read(&dropin).ok().as_deref() != Some(data.as_bytes()) {
            config::atomic_write(&dropin, data.as_bytes()).map_err(|e| e.to_string())?;
            self.run("systemctl", &["daemon-reload"], false, false)?;
            self.run("systemctl", &["restart", "docker.service"], false, false)?;
        }
        Ok(format!("Docker pulls now use {proxy}."))
    }

    pub fn clear_host_dns(&self) -> Result<(), String> {
        let marker = self.root.join("runtime/dns-backend");
        let backend = fs::read_to_string(&marker).unwrap_or_default();
        if backend.trim() == "resolved" {
            let _ = self.run("resolvectl", &["revert", "mm-host0"], false, false);
        } else if self.resolvconf_version().is_ok() {
            let bin = self.resolvconf.to_str().ok_or("Invalid resolver path")?;
            let _ = self.run(bin, &["-f", "-d", "mm-host0.micromodem"], false, false);
        }
        if self.resolvconf_version().is_ok() {
            let bin = self.resolvconf.to_str().ok_or("Invalid resolver path")?;
            let _ = self.run(bin, &["-f", "-d", "mm-host0"], false, false);
        }
        let _ = fs::remove_file(marker);
        Ok(())
    }

    fn resolvconf_version(&self) -> Result<(), String> {
        let bin = self.resolvconf.to_str().ok_or("Invalid resolver path")?;
        let text = self.run(bin, &["--version"], false, false)?;
        if text.to_ascii_lowercase().contains("openresolv") { Ok(()) } else { Err("openresolv is unavailable".into()) }
    }

    pub fn configure_host_dns(&self) -> Result<(), String> {
        let marker = self.root.join("runtime/dns-backend");
        if self.run("systemctl", &["is-active", "--quiet", "systemd-resolved.service"], false, false).is_ok() {
            config::atomic_write(&marker, b"resolved\n").map_err(|e| e.to_string())?;
            self.run("resolvectl", &["dns", "mm-host0", "10.77.0.1"], false, false)?;
            self.run("resolvectl", &["domain", "mm-host0", "~."], false, false)?;
        } else {
            self.resolvconf_version().map_err(|_| "No supported active DNS backend. Enable systemd-resolved or install openresolv before routing this computer")?;
            config::atomic_write(&marker, b"resolvconf\n").map_err(|e| e.to_string())?;
            let bin = self.resolvconf.to_str().ok_or("Invalid resolver path")?;
            self.run_with_input(bin, &["-m", "0", "-x", "-a", "mm-host0.micromodem"], false, false, &[], Some(b"nameserver 10.77.0.1\n"))?;
        }
        Ok(())
    }

    pub fn device_policy(&self, action: &str, mac: &str) -> Result<String, String> {
        if !crate::protocol::valid_mac(mac) { return Err("Invalid device MAC address".into()); }
        let config = config::load(&self.config)?;
        if config.values.downstream_mode != "wifi" && config.values.ethernet_if.is_empty() {
            return Err("per-device access requires Wi-Fi AP or a direct Ethernet client interface".into());
        }
        let (file, set, adding) = match action {
            "block" => ("blocked-clients", "blocked_clients", true),
            "unblock" => ("blocked-clients", "blocked_clients", false),
            "enable-ssh" => ("ssh-clients", "ssh_clients", true),
            "disable-ssh" => ("ssh-clients", "ssh_clients", false),
            _ => return Err("Unsupported device operation".into()),
        };
        let mac = mac.to_ascii_lowercase();
        let path = self.root.join(file);
        let mut values: Vec<String> = fs::read_to_string(&path).unwrap_or_default().lines()
            .map(str::to_ascii_lowercase)
            .filter(|value| value != &mac && crate::protocol::valid_mac(value)).collect();
        if adding { values.push(mac.clone()); }
        values.sort(); values.dedup();
        config::atomic_write(&path, format!("{}\n", values.join("\n")).as_bytes()).map_err(|e| e.to_string())?;
        fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).map_err(|e| e.to_string())?;
        if self.run("nft", &["list", "set", "inet", "micromodem", set], false, false).is_ok() {
            let element = format!("{{ {mac} }}");
            let _ = self.run("nft", &["delete", "element", "inet", "micromodem", set, &element], false, false);
            if adding { self.run("nft", &["add", "element", "inet", "micromodem", set, &element], false, false)?; }
        }
        if set == "ssh_clients"
            && let Ok(rules) = self.run("nft", &["-a", "list", "chain", "inet", "nixos-fw", "input-allow"], false, false) {
            for line in rules.lines().filter(|line| line.contains("comment \"micromodem-ssh\"")) {
                if let Some(handle) = line.split_whitespace().last().filter(|value| value.bytes().all(|b| b.is_ascii_digit())) {
                    let _ = self.run("nft", &["delete", "rule", "inet", "nixos-fw", "input-allow", "handle", handle], false, false);
                }
            }
            for ssh_mac in fs::read_to_string(&self.root.join("ssh-clients")).map_err(|e| e.to_string())?.lines() {
                self.add_ssh_rule(&config.values.downstream_if, "10.77.0.1", ssh_mac)?;
                if !config.values.ethernet_if.is_empty() {
                    self.add_ssh_rule(&config.values.ethernet_if, "10.79.0.1", ssh_mac)?;
                }
            }
        }
        let verb = match action { "block" => "blocked", "unblock" => "unblocked", "enable-ssh" => "SSH enabled for", _ => "SSH disabled for" };
        Ok(if set == "blocked_clients" { format!("Device {mac} {verb}.") } else { format!("{verb} device {mac}.") })
    }

    fn add_ssh_rule(&self, interface: &str, address: &str, mac: &str) -> Result<(), String> {
        self.run("nft", &["add", "rule", "inet", "nixos-fw", "input-allow", "iifname", interface,
            "ether", "saddr", mac, "ip", "daddr", address, "tcp", "dport", "22", "accept", "comment", "micromodem-ssh"], false, false)?;
        Ok(())
    }

    pub fn gateway_status(&self) -> Result<String, String> {
        let containers = self.run("docker", &["ps", "--filter", "name=^/micromodem-(tunnel|downstream)$", "--format", "{{.Names}} {{.Status}}"], false, false)?;
        if !containers.contains("micromodem-tunnel") {
            return Ok("Umbra MicroModem gateway is not running.\n".into());
        }
        let mut result = containers;
        if !result.ends_with('\n') { result.push('\n'); }
        if !result.contains("micromodem-downstream") {
            result.push_str("Umbra MicroModem gateway is not running completely: downstream container is missing.\n");
            return Ok(result);
        }
        let rules = self.run("ip", &["rule", "show"], false, false)?;
        if let Some(rule) = rules.lines().find(|line| line.starts_with("10900:")) {
            result.push_str(rule); result.push('\n');
            if let Ok(routes) = self.run("ip", &["route", "show", "table", "109"], false, false) {
                result.push_str(&routes);
                if !routes.ends_with('\n') { result.push('\n'); }
            }
            if Path::new("/sys/class/net/mm-host0").exists() {
                result.push_str("Transparent system tunnel is active through virtual Ethernet mm-host0.\n");
            }
        } else {
            result.push_str("Umbra MicroModem gateway is not running completely: policy route is not installed.\n");
        }
        Ok(result)
    }

    pub fn route_waydroid(&self) -> Result<(), String> {
        if !Path::new("/sys/class/net/mm-tun0").exists() { return Err("Start the gateway first".into()); }
        if !Path::new("/sys/class/net/waydroid0").exists() { return Err("Waydroid network interface is unavailable".into()); }
        let marker = self.root.join("route-waydroid");
        crate::config::atomic_write(&marker, b"").map_err(|e| e.to_string())?;
        let outcome = (|| {
            let _ = self.run("ip", &["rule", "del", "priority", "10894"], false, false);
            let _ = self.run("ip", &["rule", "del", "priority", "10902"], false, false);
            self.run("ip", &["rule", "add", "priority", "10894", "to", "192.168.240.0/24", "lookup", "main"], false, false)?;
            self.run("ip", &["route", "replace", "table", "113", "default", "dev", "mm-tun0"], false, false)?;
            self.run("ip", &["route", "replace", "prohibit", "default", "metric", "32760", "table", "113"], false, false)?;
            self.run("ip", &["rule", "add", "priority", "10902", "iif", "waydroid0", "lookup", "113"], false, false)?;
            self.run("ip", &["route", "replace", "table", "109", "192.168.240.0/24", "dev", "waydroid0", "scope", "link"], false, false)?;
            Ok::<(), String>(())
        })();
        if outcome.is_err() {
            let _ = fs::remove_file(marker);
            let _ = self.clear_waydroid();
        }
        outcome
    }

    pub fn unroute_waydroid(&self) -> Result<(), String> {
        let marker = self.root.join("route-waydroid");
        if marker.exists() { fs::remove_file(marker).map_err(|e| e.to_string())?; }
        self.clear_waydroid()
    }

    pub fn service_network(&self) -> Result<(), String> {
        let config = config::load(&self.config)?;
        if config.values.socks5_addr.is_empty() { return Err("Set the phone proxy address first".into()); }
        if !Path::new("/sys/class/net/mm-tun0").exists() { return Err("Start the gateway first".into()); }
        let namespaces = self.run("ip", &["netns", "list"], false, false)?;
        if !namespaces.lines().any(|line| line.split_whitespace().next() == Some("mm-services")) {
            self.run("ip", &["netns", "add", "mm-services"], false, false)?;
            self.run("ip", &["link", "add", "mm-svc0", "type", "veth", "peer", "name", "mm-svc1"], false, false)?;
            self.run("ip", &["link", "set", "mm-svc1", "netns", "mm-services"], false, false)?;
            self.run("ip", &["address", "add", "10.80.0.1/30", "dev", "mm-svc0"], false, false)?;
            self.run("ip", &["link", "set", "mm-svc0", "up"], false, false)?;
            self.run("ip", &["-n", "mm-services", "address", "add", "10.80.0.2/30", "dev", "mm-svc1"], false, false)?;
            self.run("ip", &["-n", "mm-services", "link", "set", "mm-svc1", "up"], false, false)?;
            self.run("ip", &["-n", "mm-services", "link", "set", "lo", "up"], false, false)?;
            self.run("ip", &["-n", "mm-services", "route", "add", "default", "via", "10.80.0.1"], false, false)?;
            self.run("ip", &["netns", "exec", "mm-services", "sysctl", "-w", "net.ipv6.conf.all.disable_ipv6=1"], false, false)?;
        }
        let _ = self.run("ip", &["rule", "del", "priority", "10904"], false, false);
        self.run("ip", &["route", "replace", "table", "112", "default", "dev", "mm-tun0"], false, false)?;
        self.run("ip", &["route", "replace", "prohibit", "default", "metric", "32760", "table", "112"], false, false)?;
        self.run("ip", &["rule", "add", "priority", "10904", "iif", "mm-svc0", "lookup", "112"], false, false)?;
        let dns = "10.77.0.1";
        if self.run("nft", &["list", "chain", "inet", "nixos-fw", "input-allow"], false, false)
            .is_ok_and(|value| !value.contains("comment \"micromodem-services\"")) {
            self.run("nft", &["add", "rule", "inet", "nixos-fw", "input-allow", "iifname", "mm-svc0", "ip", "daddr", dns,
                "meta", "l4proto", "{ tcp, udp }", "th", "dport", "53", "accept", "comment", "micromodem-services"], false, false)?;
        }
        let resolver = Path::new("/run/micromodem/service-resolv.conf");
        config::atomic_write(resolver, format!("nameserver {dns}\n").as_bytes()).map_err(|e| e.to_string())?;
        fs::set_permissions(resolver, fs::Permissions::from_mode(0o644)).map_err(|e| e.to_string())
    }

    pub(crate) fn clear_waydroid(&self) -> Result<(), String> {
        let _ = self.run("ip", &["rule", "del", "priority", "10894"], false, false);
        let _ = self.run("ip", &["rule", "del", "priority", "10902"], false, false);
        let _ = self.run("ip", &["route", "flush", "table", "113"], false, false);
        let _ = self.run("ip", &["route", "del", "table", "109", "192.168.240.0/24"], false, false);
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn policy_file_updates_without_arbitrary_commands() {
        let dir = tempfile::tempdir().unwrap();
        let bin = dir.path().join("bin");
        fs::create_dir(&bin).unwrap();
        let nft = bin.join("nft");
        fs::write(&nft, "#!/bin/sh\nexit 1\n").unwrap();
        fs::set_permissions(&nft, fs::Permissions::from_mode(0o755)).unwrap();
        let mut runtime = Runtime::default();
        runtime.path = bin.display().to_string();
        runtime.root = dir.path().join("state");
        runtime.config = dir.path().join("config.json");
        let mut value = config::Input::default();
        value.socks5_addr = "192.0.2.1".into();
        value.downstream_if = "wlan0".into();
        value.downstream_mode = "wifi".into();
        value.wifi_passphrase = "password123".into();
        config::save(&runtime.config, &value).unwrap();
        assert_eq!(runtime.device_policy("block", "AA:BB:CC:DD:EE:FF").unwrap(), "Device aa:bb:cc:dd:ee:ff blocked.");
        assert_eq!(fs::read_to_string(runtime.root.join("blocked-clients")).unwrap(), "aa:bb:cc:dd:ee:ff\n");
        runtime.device_policy("unblock", "AA:BB:CC:DD:EE:FF").unwrap();
        assert!(!fs::read_to_string(runtime.root.join("blocked-clients")).unwrap().contains("aa:bb"));
        assert!(runtime.device_policy("block", "AA:BB:CC:DD:EE:FF;id").is_err());
    }

    #[test]
    fn status_detects_partial_start_without_compose() {
        let dir = tempfile::tempdir().unwrap();
        let bin = dir.path().join("bin");
        fs::create_dir(&bin).unwrap();
        for (name, script) in [
            ("docker", "#!/bin/sh\necho 'micromodem-tunnel Up 1 minute'\n"),
            ("ip", "#!/bin/sh\nexit 0\n"),
        ] {
            let path = bin.join(name);
            fs::write(&path, script).unwrap();
            fs::set_permissions(&path, fs::Permissions::from_mode(0o755)).unwrap();
        }
        let mut runtime = Runtime::default();
        runtime.path = bin.display().to_string();
        runtime.root = dir.path().join("state");
        assert!(runtime.gateway_status().unwrap().contains("downstream container is missing"));
    }
}
