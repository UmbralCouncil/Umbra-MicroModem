use crate::{config::StoredValues, protocol::valid_mac, runtime::Runtime};
use std::fs;

impl Runtime {
    pub(crate) fn install_firewall(&self, values: &StoredValues) -> Result<(), String> {
        self.best_effort("nft", &["delete", "table", "inet", "micromodem"]);
        let downstream = &values.downstream_if;
        let ethernet = &values.ethernet_if;
        let mut rules = format!(r#"table inet micromodem {{
  set blocked_clients {{ type ether_addr; }}
  set ssh_clients {{ type ether_addr; }}
  chain forward {{
    type filter hook forward priority -5; policy accept;
    iifname "waydroid0" meta nfproto ipv6 drop
    iifname "mm-svc0" oifname "mm-tun0" accept
    iifname "mm-svc0" drop
    iifname "{downstream}" ether saddr @blocked_clients counter drop
    iifname "{downstream}" oifname "mm-tun0" tcp flags syn tcp option maxseg size set rt mtu
    iifname "{downstream}" oifname "mm-tun0" counter accept
"#);
        if !ethernet.is_empty() {
            rules.push_str(&format!(r#"    iifname "{ethernet}" ether saddr @blocked_clients counter drop
    iifname "{ethernet}" oifname "mm-tun0" tcp flags syn tcp option maxseg size set rt mtu
    iifname "{ethernet}" oifname "mm-tun0" counter accept
    iifname "mm-tun0" oifname "{ethernet}" counter accept
"#));
        }
        rules.push_str(&format!(r#"    iifname "mm-tun0" oifname "{downstream}" counter accept
    iifname "mm-host-gw0" oifname "mm-tun0" tcp flags syn tcp option maxseg size set rt mtu
    iifname "mm-host-gw0" oifname "mm-tun0" counter accept
    iifname "waydroid0" oifname "mm-tun0" tcp flags syn tcp option maxseg size set rt mtu
    iifname "waydroid0" oifname "mm-tun0" counter accept
    iifname "mm-tun0" oifname "waydroid0" counter accept
    iifname "{downstream}" drop
    oifname "{downstream}" drop
"#));
        if !ethernet.is_empty() { rules.push_str(&format!("    iifname \"{ethernet}\" drop\n    oifname \"{ethernet}\" drop\n")); }
        rules.push_str(&format!(r#"  }}
  chain input {{
    type filter hook input priority -5; policy accept;
    iifname "waydroid0" meta nfproto ipv6 drop
    iifname "mm-svc0" ip daddr 10.77.0.1 meta l4proto {{ tcp, udp }} th dport 53 accept
    iifname "mm-svc0" drop
    iifname "{downstream}" ether saddr @blocked_clients counter drop
    iifname "{downstream}" meta nfproto ipv6 drop
    iifname "{downstream}" ct state established,related accept
    iifname "{downstream}" udp dport {{ 67, 68 }} accept
    iifname "{downstream}" ip daddr 10.77.0.1 meta l4proto {{ tcp, udp }} th dport 53 accept
    iifname "{downstream}" ip daddr 10.77.0.1 icmp type echo-request accept
    iifname "{downstream}" ether saddr @ssh_clients ip daddr 10.77.0.1 tcp dport 22 accept
"#));
        if !ethernet.is_empty() {
            rules.push_str(&format!(r#"    iifname "{ethernet}" ether saddr @blocked_clients counter drop
    iifname "{ethernet}" meta nfproto ipv6 drop
    iifname "{ethernet}" ct state established,related accept
    iifname "{ethernet}" udp dport {{ 67, 68 }} accept
    iifname "{ethernet}" ip daddr 10.79.0.1 meta l4proto {{ tcp, udp }} th dport 53 accept
    iifname "{ethernet}" ip daddr 10.79.0.1 icmp type echo-request accept
    iifname "{ethernet}" ether saddr @ssh_clients ip daddr 10.79.0.1 tcp dport 22 accept
    iifname "{ethernet}" drop
"#));
        }
        rules.push_str(&format!("    iifname \"{downstream}\" drop\n  }}\n}}\n"));
        self.nft_batch(&rules)?;
        for (file, set) in [("blocked-clients", "blocked_clients"), ("ssh-clients", "ssh_clients")] {
            if let Ok(list) = fs::read_to_string(self.root.join(file)) {
                for mac in list.lines().filter(|value| valid_mac(value)) {
                    let element = format!("{{ {mac} }}");
                    self.run("nft", &["add", "element", "inet", "micromodem", set, &element], false, false)?;
                }
            }
        }
        if self.run("nft", &["list", "chain", "inet", "nixos-fw", "input-allow"], false, false).is_ok() {
            self.remove_tagged_rules("input-allow", &["micromodem-dhcp", "micromodem-dns", "micromodem-ssh"]);
            self.run("nft", &["add", "rule", "inet", "nixos-fw", "input-allow", "iifname", downstream, "udp", "dport", "67", "accept", "comment", "micromodem-dhcp"], false, false)?;
            self.run("nft", &["add", "rule", "inet", "nixos-fw", "input-allow", "iifname", downstream, "ip", "daddr", "10.77.0.1", "meta", "l4proto", "{ tcp, udp }", "th", "dport", "53", "accept", "comment", "micromodem-dns"], false, false)?;
            if !ethernet.is_empty() {
                self.run("nft", &["add", "rule", "inet", "nixos-fw", "input-allow", "iifname", ethernet, "udp", "dport", "67", "accept", "comment", "micromodem-dhcp"], false, false)?;
                for transport in ["tcp", "udp"] {
                    self.run("nft", &["add", "rule", "inet", "nixos-fw", "input-allow", "iifname", ethernet, "ip", "daddr", "10.79.0.1", transport, "dport", "53", "accept", "comment", "micromodem-dns"], false, false)?;
                }
            }
            if let Ok(list) = fs::read_to_string(self.root.join("ssh-clients")) {
                for mac in list.lines().filter(|value| valid_mac(value)) {
                    self.run("nft", &["add", "rule", "inet", "nixos-fw", "input-allow", "iifname", downstream, "ether", "saddr", mac, "ip", "daddr", "10.77.0.1", "tcp", "dport", "22", "accept", "comment", "micromodem-ssh"], false, false)?;
                    if !ethernet.is_empty() {
                        self.run("nft", &["add", "rule", "inet", "nixos-fw", "input-allow", "iifname", ethernet, "ether", "saddr", mac, "ip", "daddr", "10.79.0.1", "tcp", "dport", "22", "accept", "comment", "micromodem-ssh"], false, false)?;
                    }
                }
            }
        }
        if self.run("nft", &["list", "chain", "inet", "nixos-fw", "rpfilter-allow"], false, false).is_ok() {
            self.remove_tagged_rules("rpfilter-allow", &["micromodem-rpfilter"]);
            for name in if values.route_host == "1" { vec!["mm-tun0", "mm-host-gw0"] } else { vec!["mm-tun0"] } {
                self.run("nft", &["add", "rule", "inet", "nixos-fw", "rpfilter-allow", "iifname", name, "accept", "comment", "micromodem-rpfilter"], false, false)?;
            }
        }
        Ok(())
    }
}
