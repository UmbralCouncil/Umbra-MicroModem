//! Fixed privileged operations. Paths are installer-owned, never client input.
use crate::{config, protocol::{Request, valid_mac}};
use std::fs::{self, File};
use std::io::{Read, Seek, SeekFrom, Write};
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

pub struct Runtime {
    pub root: PathBuf,
    pub config: PathBuf,
    pub gateway: PathBuf,
    pub assets: PathBuf,
    pub legacy_gateway: PathBuf,
    pub resolvconf: PathBuf,
    pub path: String,
    pub docker_dropin_etc: PathBuf,
    pub docker_dropin_run: PathBuf,
    pub tun_device: PathBuf,
}

impl Default for Runtime {
    fn default() -> Self {
        Self {
            root: "/var/lib/micromodem/gateway".into(),
            config: "/etc/micromodem/config.json".into(),
            gateway: "/usr/libexec/micromodem/micromodem-gateway".into(),
            assets: "/usr/share/micromodem/gateway".into(),
            legacy_gateway: "/usr/libexec/micromodem/legacy-gateway".into(),
            resolvconf: "resolvconf".into(),
            path: "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin".into(),
            docker_dropin_etc: "/etc/systemd/system/docker.service.d".into(),
            docker_dropin_run: "/run/systemd/system/docker.service.d".into(),
            tun_device: "/dev/net/tun".into(),
        }
    }
}

impl Runtime {
    pub fn dispatch(&self, request: Request) -> Result<String, String> {
        use Request::*;
        match request {
            Ping => Ok("Ready".into()),
            ReadConfig => serde_json::to_string(&config::load(&self.config)?.public()).map_err(|e| e.to_string()),
            SaveConfig { values } => { config::save(&self.config, &values)?; Ok("Configuration saved.".into()) },
            DockerCheck => self.run("docker", &["info", "--format", "{{.ServerVersion}}"], false, false),
            Leases => self.run("docker", &["exec", "micromodem-downstream", "cat", "/tmp/dnsmasq.leases"], false, false),
            Logs => {
                let tunnel = self.run("docker", &["logs", "--tail", "80", "micromodem-tunnel"], false, false)?;
                let downstream = self.run("docker", &["logs", "--tail", "80", "micromodem-downstream"], false, false)?;
                Ok(format!("{tunnel}\n{downstream}"))
            }
            Policies => {
                let mut result = serde_json::Map::new();
                for name in ["blocked-clients", "ssh-clients"] {
                    let path = self.root.join(name);
                    result.insert(name.into(), fs::read_to_string(path).unwrap_or_default().into());
                }
                Ok(serde_json::Value::Object(result).to_string())
            }
            Workloads => serde_json::to_string(&self.discover_workloads()?).map_err(|e| e.to_string()),
            RouteWorkload { target, enable } => {
                if self.legacy_active()? {
                    return Err("Workload routing becomes available after the next planned gateway restart".into());
                }
                self.apply_workload(&target, enable)
            }
            Block { mac } => self.device("block", &mac),
            Unblock { mac } => self.device("unblock", &mac),
            EnableSsh { mac } => self.device("enable-ssh", &mac),
            DisableSsh { mac } => self.device("disable-ssh", &mac),
            Status => self.gateway_status(),
            Start => {
                if Path::new("/sys/class/net/mm-tun0").exists() {
                    return Err("Gateway is already running; use Restart to apply new settings".into());
                }
                config::render(&self.config, &self.root)?;
                self.start_gateway()
            }
            Stop => {
                self.ensure_no_routes()?;
                if !self.root.join(".env").exists() { return Ok("Umbra MicroModem gateway is not running.".into()); }
                if self.legacy_active()? { self.legacy_run("stop", &[]) } else { self.stop_gateway() }
            }
            Restart => {
                self.ensure_no_routes()?;
                if self.legacy_active()? { self.legacy_run("stop", &[])?; }
                else if self.root.join(".env").exists() { self.stop_gateway()?; }
                config::render(&self.config, &self.root)?;
                self.start_gateway()
            }
            SetupDockerProxy => {
                if Path::new("/sys/class/net/mm-tun0").exists() {
                    return Err("Gateway is already running; use Restart to apply new settings".into());
                }
                config::render(&self.config, &self.root)?;
                self.configure_docker_proxy()
            }
        }
    }

    fn device(&self, action: &str, mac: &str) -> Result<String, String> {
        if !valid_mac(mac) { return Err("Invalid device MAC address".into()); }
        if !self.root.join(".env").exists() { return Ok("Umbra MicroModem gateway is not running.".into()); }
        if self.legacy_active()? { self.legacy_run(action, &[mac]) }
        else { self.device_policy(action, mac) }
    }

    fn legacy_active(&self) -> Result<bool, String> {
        if !Path::new("/sys/class/net/mm-tun0").exists() || !self.root.join(".env").exists() { return Ok(false); }
        Ok(!fs::read_to_string(self.root.join(".env")).map_err(|e| e.to_string())?.contains("WIFI_PSK_FILE="))
    }

    fn ensure_no_routes(&self) -> Result<(), String> {
        if self.root.join("route-waydroid").exists() || !self.routed_services()?.is_empty() {
            return Err("Disable routed services before stopping or restarting the gateway".into());
        }
        Ok(())
    }

    fn legacy_run(&self, action: &str, rest: &[&str]) -> Result<String, String> {
        if !self.legacy_gateway.exists() { return Err("Legacy gateway compatibility assets are missing".into()); }
        let mut args = vec![action]; args.extend_from_slice(rest);
        self.run(self.legacy_gateway.to_str().ok_or("Invalid legacy gateway path")?, &args, true, false)
    }

    pub(crate) fn gateway_run(&self, action: &str, rest: &[&str], cleanup: bool) -> Result<String, String> {
        let mut args = vec![action]; args.extend_from_slice(rest);
        self.run(self.gateway.to_str().ok_or("Invalid gateway path")?, &args, true, cleanup)
    }

    pub(crate) fn run(&self, program: &str, args: &[&str], gateway: bool, cleanup: bool) -> Result<String, String> {
        self.run_with_env(program, args, gateway, cleanup, &[])
    }

    pub(crate) fn run_with_env(&self, program: &str, args: &[&str], gateway: bool, cleanup: bool, extra_env: &[(&str, String)]) -> Result<String, String> {
        self.run_with_input(program, args, gateway, cleanup, extra_env, None)
    }

    pub(crate) fn run_with_input(&self, program: &str, args: &[&str], gateway: bool, cleanup: bool, extra_env: &[(&str, String)], input: Option<&[u8]>) -> Result<String, String> {
        let parent = self.root.parent().ok_or("Invalid state root")?;
        let output = tempfile::tempfile().map_err(|e| e.to_string())?;
        let stderr = output.try_clone().map_err(|e| e.to_string())?;
        let mut command = Command::new(program);
        command.args(args).env_clear().env("PATH", &self.path).env("HOME", parent)
            .env("DOCKER_CONFIG", parent.join("docker"))
            .current_dir(if self.root.exists() { &self.root } else { Path::new("/") })
            .stdout(Stdio::from(output.try_clone().map_err(|e| e.to_string())?)).stderr(Stdio::from(stderr));
        if gateway {
            command.env("MICROMODEM_STATE_DIR", &self.root).env("MICROMODEM_ASSETS_DIR", &self.assets)
                .env("MICROMODEM_RESOLVCONF", &self.resolvconf);
        }
        for (key, value) in extra_env { command.env(key, value); }
        if input.is_some() { command.stdin(Stdio::piped()); }
        command.process_group(0);
        unsafe {
            command.pre_exec(|| {
                let limit = libc::rlimit { rlim_cur: 2_000_000, rlim_max: 2_000_000 };
                if libc::setrlimit(libc::RLIMIT_FSIZE, &limit) != 0 { return Err(std::io::Error::last_os_error()); }
                Ok(())
            });
        }
        let mut child = command.spawn().map_err(|e| e.to_string())?;
        if let Some(input) = input {
            child.stdin.take().ok_or("Missing child stdin")?.write_all(input).map_err(|e| e.to_string())?;
        }
        let deadline = Instant::now() + Duration::from_secs(if cleanup { 30 } else { 300 });
        let status = loop {
            if let Some(status) = child.try_wait().map_err(|e| e.to_string())? { break status; }
            if Instant::now() >= deadline {
                unsafe { libc::killpg(child.id() as i32, libc::SIGKILL); }
                let _ = child.wait();
                if gateway && !cleanup && args.first().is_some_and(|a| *a == "start" || *a == "restart") {
                    self.gateway_run("stop", &[], true).map_err(|_| "Gateway operation timed out and cleanup failed; inspect journalctl -u micromodem.service")?;
                }
                return Err("Gateway operation timed out".into());
            }
            thread::sleep(Duration::from_millis(50));
        };
        let mut output = File::from(output);
        let length = output.seek(SeekFrom::End(0)).map_err(|e| e.to_string())?;
        output.seek(SeekFrom::Start(length.saturating_sub(262_144))).map_err(|e| e.to_string())?;
        let mut bytes = Vec::new();
        output.take(262_144).read_to_end(&mut bytes).map_err(|e| e.to_string())?;
        let text = String::from_utf8_lossy(&bytes).into_owned();
        if !status.success() {
            eprintln!("{text}");
            if let Some(line) = text.lines().rev().find(|line| line.starts_with("micromodem-gateway: ")) {
                return Err(format!("{}; details: journalctl -u micromodem.service", line.chars().take(400).collect::<String>()));
            }
            let detail = text.lines().rev().find(|line| !line.trim().is_empty())
                .map(|line| line.chars().take(300).collect::<String>())
                .unwrap_or_else(|| format!("exit status {status}"));
            let name = Path::new(program).file_name().and_then(|value| value.to_str()).unwrap_or("command");
            return Err(format!("{name} failed: {detail}; details: journalctl -u micromodem.service"));
        }
        Ok(text)
    }
}
