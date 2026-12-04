use crate::{config::atomic_write, runtime::Runtime};
use serde::Serialize;
use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};

const WAYDROID: &str = "waydroid-container.service";
const DROPINS: &str = "/run/systemd/system";
const POLICY: &str = "/etc/micromodem/route-services.json";

#[derive(Clone, Serialize)]
pub struct Workload {
    id: String,
    label: String,
    supported: bool,
    routed: bool,
    running: bool,
    reason: String,
}

fn valid_unit(name: &str) -> bool {
    let stem = name.strip_suffix(".service").unwrap_or("");
    !stem.is_empty() && stem.bytes().all(|b| b.is_ascii_alphanumeric() || b"_@.-".contains(&b))
}

fn denied(name: &str) -> bool {
    let lower = name.to_ascii_lowercase();
    name.starts_with("micromodem.") || name.starts_with("docker.") || lower.contains("vpn") || lower.contains("proton")
}

impl Runtime {
    fn approved_services(&self) -> Result<HashSet<String>, String> {
        let path = Path::new(POLICY);
        if !path.exists() { return Ok(HashSet::new()); }
        let values: Vec<String> = serde_json::from_slice(&fs::read(path).map_err(|e| e.to_string())?)
            .map_err(|_| "Invalid administrator service-routing policy")?;
        if values.iter().any(|v| !valid_unit(v)) { return Err("Invalid administrator service-routing policy".into()); }
        Ok(values.into_iter().collect())
    }

    pub(crate) fn routed_services(&self) -> Result<Vec<String>, String> {
        let mut result = Vec::new();
        for entry in fs::read_dir(DROPINS).map_err(|e| e.to_string())? {
            let entry = entry.map_err(|e| e.to_string())?;
            let name = entry.file_name().to_string_lossy().into_owned();
            if let Some(unit) = name.strip_suffix(".d")
                && valid_unit(unit)
                && entry.path().join("90-micromodem-route.conf").exists() {
                    result.push(unit.to_owned());
                }
        }
        result.sort();
        Ok(result)
    }

    fn running_services(&self) -> Result<Vec<(String, String)>, String> {
        let output = self.run("systemctl", &["list-units", "--type=service", "--state=running", "--output=json", "--no-pager"], false, false)?;
        let rows: Vec<serde_json::Value> = serde_json::from_str(&output).map_err(|_| "Invalid system service discovery response")?;
        Ok(rows.into_iter().filter_map(|row| {
            let name = row.get("unit")?.as_str()?;
            if !valid_unit(name) { return None; }
            Some((name.to_owned(), row.get("description").and_then(|value| value.as_str()).unwrap_or(name).to_owned()))
        }).collect())
    }

    pub fn discover_workloads(&self) -> Result<Vec<Workload>, String> {
        let allowed = self.approved_services()?;
        let managed: HashSet<_> = self.routed_services()?.into_iter().collect();
        let running = self.running_services()?;
        let waydroid_running = running.iter().any(|(name, _)| name == WAYDROID)
            && Path::new("/sys/class/net/waydroid0").exists();
        let mut result = Vec::new();
        for (name, description) in running {
            if name == WAYDROID { continue; }
            let blocked = denied(&name);
            if !managed.contains(&name) && (!allowed.contains(&name) || blocked) { continue; }
            result.push(Workload {
                id: name.clone(), label: description, supported: true, routed: managed.contains(&name), running: true,
                reason: if !allowed.contains(&name) || blocked { "Remove obsolete managed route" } else { "Restart into gateway namespace" }.into(),
            });
        }
        for name in &managed {
            if result.iter().any(|row| &row.id == name) { continue; }
            result.push(Workload { id: name.clone(), label: format!("{name} (stopped)"), supported: true, routed: true,
                running: false, reason: "Remove this saved route before stopping the gateway".into() });
        }
        let waydroid_route = self.root.join("route-waydroid").exists();
        if waydroid_running || waydroid_route {
            result.push(Workload { id: WAYDROID.into(), label: "Waydroid".into(), supported: true,
                routed: waydroid_route, running: waydroid_running,
                reason: if waydroid_running { "Route Waydroid traffic without restarting it" }
                        else { "Remove saved Waydroid route; its network interface is unavailable" }.into() });
        }
        result.sort_by(|a, b| a.id.cmp(&b.id));
        Ok(result)
    }

    pub fn apply_workload(&self, target: &str, enable: bool) -> Result<String, String> {
        if !valid_unit(target) { return Err("Invalid service name".into()); }
        if target == WAYDROID {
            let marker = self.root.join("route-waydroid");
            if enable {
                if marker.exists() { return Ok("Waydroid already has gateway routing enabled.".into()); }
                if !Path::new("/sys/class/net/waydroid0").exists() || !self.running_services()?.iter().any(|(name, _)| name == WAYDROID) {
                    return Err("Waydroid must be running with waydroid0 available".into());
                }
                self.route_waydroid()?;
            } else {
                if !marker.exists() { return Err("Waydroid has no managed route to remove".into()); }
                self.unroute_waydroid()?;
            }
            return Ok(format!("Waydroid gateway routing {}.", if enable { "enabled" } else { "disabled" }));
        }
        let managed = self.routed_services()?.contains(&target.to_owned());
        if enable && (denied(target) || !self.approved_services()?.contains(target)) {
            return Err("Service is not approved for namespace routing".into());
        }
        if !enable && !managed { return Err("Service has no managed route to remove".into()); }
        if enable && managed { return Ok(format!("{target} already has gateway routing enabled.")); }
        let running = self.running_services()?.iter().any(|(name, _)| name == target);
        if enable && !running { return Err("Service must be running to enable routing".into()); }
        let dropin = PathBuf::from(DROPINS).join(format!("{target}.d/90-micromodem-route.conf"));
        let prior = fs::read(&dropin).ok();
        if enable {
            self.service_network()?;
            fs::create_dir_all(dropin.parent().ok_or("Invalid drop-in path")?).map_err(|e| e.to_string())?;
            atomic_write(&dropin, b"[Service]\nNetworkNamespacePath=/run/netns/mm-services\nBindReadOnlyPaths=/run/micromodem/service-resolv.conf:/etc/resolv.conf\n").map_err(|e| e.to_string())?;
        } else if dropin.exists() {
            fs::remove_file(&dropin).map_err(|e| e.to_string())?;
        }
        let activate = || -> Result<(), String> {
            self.run("systemctl", &["daemon-reload"], false, false)?;
            if running { self.run("systemctl", &["restart", target], false, false)?; }
            Ok(())
        };
        if let Err(error) = activate() {
            match prior {
                Some(bytes) => { let _ = atomic_write(&dropin, &bytes); },
                None => { let _ = fs::remove_file(&dropin); },
            }
            let _ = activate();
            return Err(error);
        }
        Ok(format!("{target}: gateway routing {}{}.", if enable { "enabled" } else { "disabled" }, if running { " and restarted" } else { "" }))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn authorization_is_not_service_name_guessing() {
        assert!(!valid_unit("../../sshd.service"));
        assert!(!valid_unit("a.service\nExecStart=/bin/sh"));
        assert!(valid_unit("waydroid-container.service"));
        assert!(denied("proton-vpn.service"));
        assert!(denied("docker.service"));
    }
}
