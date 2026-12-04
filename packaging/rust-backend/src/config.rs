//! Root-owned configuration and Wi-Fi PSK derivation. No shell evaluation.
use pbkdf2::pbkdf2_hmac;
use serde::{Deserialize, Serialize};
use sha1::Sha1;
use std::fs;
use std::io::{self, Write};
use std::net::Ipv4Addr;
use std::path::Path;

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Input {
    #[serde(rename = "SOCKS5_ADDR")]
    pub socks5_addr: String,
    #[serde(rename = "SOCKS5_PORT")]
    pub socks5_port: String,
    #[serde(rename = "ROUTE_HOST")]
    pub route_host: String,
    #[serde(rename = "DOWNSTREAM_IF")]
    pub downstream_if: String,
    #[serde(rename = "ETHERNET_IF")]
    pub ethernet_if: String,
    #[serde(rename = "DOWNSTREAM_MODE")]
    pub downstream_mode: String,
    #[serde(rename = "WIFI_SSID")]
    pub wifi_ssid: String,
    #[serde(rename = "WIFI_CHANNEL")]
    pub wifi_channel: String,
    #[serde(rename = "WIFI_COUNTRY")]
    pub wifi_country: String,
    #[serde(rename = "WIFI_BAND")]
    pub wifi_band: String,
    #[serde(rename = "WIFI_CLIENT_ISOLATION")]
    pub wifi_client_isolation: String,
    #[serde(rename = "WIFI_PASSPHRASE")]
    pub wifi_passphrase: String,
}

impl Default for Input {
    fn default() -> Self {
        Self {
            socks5_addr: String::new(), socks5_port: "8228".into(), route_host: "0".into(),
            downstream_if: String::new(), ethernet_if: String::new(), downstream_mode: "ethernet".into(),
            wifi_ssid: "Umbra MicroModem".into(), wifi_channel: "6".into(), wifi_country: "US".into(),
            wifi_band: "2.4".into(), wifi_client_isolation: "1".into(), wifi_passphrase: String::new(),
        }
    }
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Stored {
    #[serde(flatten)]
    pub values: StoredValues,
    #[serde(rename = "WIFI_PSK")]
    pub wifi_psk: String,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct StoredValues {
    #[serde(rename = "SOCKS5_ADDR")]
    pub socks5_addr: String,
    #[serde(rename = "SOCKS5_PORT")]
    pub socks5_port: String,
    #[serde(rename = "ROUTE_HOST")]
    pub route_host: String,
    #[serde(rename = "DOWNSTREAM_IF")]
    pub downstream_if: String,
    #[serde(rename = "ETHERNET_IF")]
    pub ethernet_if: String,
    #[serde(rename = "DOWNSTREAM_MODE")]
    pub downstream_mode: String,
    #[serde(rename = "WIFI_SSID")]
    pub wifi_ssid: String,
    #[serde(rename = "WIFI_CHANNEL")]
    pub wifi_channel: String,
    #[serde(rename = "WIFI_COUNTRY")]
    pub wifi_country: String,
    #[serde(rename = "WIFI_BAND")]
    pub wifi_band: String,
    #[serde(rename = "WIFI_CLIENT_ISOLATION")]
    pub wifi_client_isolation: String,
}

impl From<&Input> for StoredValues {
    fn from(value: &Input) -> Self {
        Self {
            socks5_addr: value.socks5_addr.clone(), socks5_port: value.socks5_port.clone(),
            route_host: value.route_host.clone(), downstream_if: value.downstream_if.clone(),
            ethernet_if: value.ethernet_if.clone(), downstream_mode: value.downstream_mode.clone(),
            wifi_ssid: value.wifi_ssid.clone(), wifi_channel: value.wifi_channel.clone(),
            wifi_country: value.wifi_country.clone(), wifi_band: value.wifi_band.clone(),
            wifi_client_isolation: value.wifi_client_isolation.clone(),
        }
    }
}

impl Stored {
    pub fn public(&self) -> Input {
        Input {
            socks5_addr: self.values.socks5_addr.clone(), socks5_port: self.values.socks5_port.clone(),
            route_host: self.values.route_host.clone(), downstream_if: self.values.downstream_if.clone(),
            ethernet_if: self.values.ethernet_if.clone(), downstream_mode: self.values.downstream_mode.clone(),
            wifi_ssid: self.values.wifi_ssid.clone(), wifi_channel: self.values.wifi_channel.clone(),
            wifi_country: self.values.wifi_country.clone(), wifi_band: self.values.wifi_band.clone(),
            wifi_client_isolation: self.values.wifi_client_isolation.clone(),
            wifi_passphrase: String::new(),
        }
    }
}

pub fn load(path: &Path) -> Result<Stored, String> {
    if !path.exists() {
        return Ok(Stored { values: StoredValues::from(&Input::default()), wifi_psk: String::new() });
    }
    let mut value: serde_json::Value = serde_json::from_slice(&fs::read(path).map_err(|e| e.to_string())?)
        .map_err(|e| e.to_string())?;
    if value.get("WIFI_BAND").is_none() {
        let channel = value.get("WIFI_CHANNEL").and_then(|v| v.as_str()).unwrap_or("6").parse::<u16>().map_err(|e| e.to_string())?;
        value["WIFI_BAND"] = serde_json::Value::String(if channel > 14 { "5" } else { "2.4" }.into());
    }
    if value.get("WIFI_CLIENT_ISOLATION").is_none() {
        value["WIFI_CLIENT_ISOLATION"] = serde_json::Value::String("1".into());
    }
    serde_json::from_value(value).map_err(|e| format!("Invalid stored configuration: {e}"))
}

pub fn validate(value: &Input) -> Result<(), String> {
    for field in [
        &value.socks5_addr, &value.socks5_port, &value.route_host, &value.downstream_if,
        &value.ethernet_if, &value.downstream_mode, &value.wifi_ssid, &value.wifi_channel,
        &value.wifi_country, &value.wifi_band, &value.wifi_client_isolation, &value.wifi_passphrase,
    ] {
        if field.len() > 256 || field.chars().any(|c| c.is_control()) {
            return Err("Invalid configuration value".into());
        }
    }
    value.socks5_addr.parse::<Ipv4Addr>().map_err(|_| "The gateway currently requires an IPv4 proxy address")?;
    let port = value.socks5_port.parse::<u16>().map_err(|_| "Invalid proxy port")?;
    if port == 0 || value.socks5_port.is_empty() || value.socks5_port.len() > 5 || !value.socks5_port.bytes().all(|b| b.is_ascii_digit()) {
        return Err("Invalid proxy port".into());
    }
    fn iface(name: &str) -> bool {
        let bytes = name.as_bytes();
        !bytes.is_empty() && bytes.len() <= 15 && (bytes[0].is_ascii_alphanumeric() || bytes[0] == b'_')
            && bytes.iter().all(|b| b.is_ascii_alphanumeric() || b"_.:-".contains(b))
    }
    if !iface(&value.downstream_if) || (!value.ethernet_if.is_empty() && !iface(&value.ethernet_if)) {
        return Err("Invalid interface".into());
    }
    if !value.ethernet_if.is_empty() && value.ethernet_if == value.downstream_if {
        return Err("Interfaces must differ".into());
    }
    if !["0", "1"].contains(&value.route_host.as_str()) || !["wifi", "ethernet"].contains(&value.downstream_mode.as_str()) {
        return Err("Invalid mode".into());
    }
    if !(1..=32).contains(&value.wifi_ssid.len()) {
        return Err("SSID must be 1–32 bytes".into());
    }
    let channel = value.wifi_channel.parse::<u16>().map_err(|_| "Invalid channel")?;
    if value.wifi_channel.is_empty() || value.wifi_channel.len() > 3 || !value.wifi_channel.bytes().all(|b| b.is_ascii_digit()) || !(1..=196).contains(&channel) {
        return Err("Invalid channel".into());
    }
    if value.wifi_band != "2.4" && value.wifi_band != "5" {
        return Err("Invalid Wi-Fi band".into());
    }
    if value.wifi_client_isolation != "0" && value.wifi_client_isolation != "1" {
        return Err("Invalid Wi-Fi client isolation setting".into());
    }
    let five = (36..=64).step_by(4).chain((100..=144).step_by(4)).chain((149..=177).step_by(4)).any(|c| c == channel);
    if (value.wifi_band == "2.4" && !(1..=14).contains(&channel)) || (value.wifi_band == "5" && !five) {
        return Err("Channel does not match the selected Wi-Fi band".into());
    }
    if value.wifi_country.len() != 2 || !value.wifi_country.bytes().all(|b| b.is_ascii_uppercase()) {
        return Err("Invalid country".into());
    }
    if !value.wifi_passphrase.is_empty() && (!value.wifi_passphrase.is_ascii() || !(8..=63).contains(&value.wifi_passphrase.len())) {
        return Err("Wi-Fi password must be 8–63 ASCII characters".into());
    }
    Ok(())
}

pub fn save(path: &Path, value: &Input) -> Result<(), String> {
    validate(value)?;
    let old = load(path)?;
    if value.wifi_passphrase.is_empty() && !old.wifi_psk.is_empty() && value.wifi_ssid != old.values.wifi_ssid {
        return Err("Enter the password again when changing SSID".into());
    }
    let psk = if value.wifi_passphrase.is_empty() { old.wifi_psk } else {
        let mut out = [0u8; 32];
        pbkdf2_hmac::<Sha1>(value.wifi_passphrase.as_bytes(), value.wifi_ssid.as_bytes(), 4096, &mut out);
        out.iter().map(|b| format!("{b:02x}")).collect()
    };
    if value.downstream_mode == "wifi" && psk.is_empty() {
        return Err("Set a Wi-Fi password before enabling Wi-Fi".into());
    }
    let stored = Stored { values: StoredValues::from(value), wifi_psk: psk };
    let mut data = serde_json::to_vec_pretty(&stored).map_err(|e| e.to_string())?;
    data.push(b'\n');
    atomic_write(path, &data).map_err(|e| e.to_string())
}

pub fn render(config: &Path, root: &Path) -> Result<(), String> {
    let stored = load(config)?;
    atomic_write(&root.join("wifi.psk"), format!("{}\n", stored.wifi_psk).as_bytes()).map_err(|e| e.to_string())?;
    let values = stored.values;
    let ssid_hex: String = values.wifi_ssid.bytes().map(|b| format!("{b:02x}")).collect();
    let settings = [
        ("SOCKS5_ADDR", values.socks5_addr), ("SOCKS5_PORT", values.socks5_port),
        ("ROUTE_HOST", values.route_host), ("DOWNSTREAM_IF", values.downstream_if),
        ("ETHERNET_IF", values.ethernet_if), ("DOWNSTREAM_MODE", values.downstream_mode),
        ("WIFI_CHANNEL", values.wifi_channel), ("WIFI_COUNTRY", values.wifi_country),
        ("WIFI_BAND", values.wifi_band), ("WIFI_CLIENT_ISOLATION", values.wifi_client_isolation),
        ("WIFI_PSK_FILE", root.join("wifi.psk").display().to_string()),
        ("WIFI_SSID_HEX", ssid_hex),
    ];
    let mut output = String::new();
    for (key, value) in settings {
        // Shell data is constrained by validation; single quote needs explicit escaping.
        output.push_str(&format!("{key}='{}'\n", value.replace('\'', "'\\''")));
    }
    atomic_write(&root.join(".env"), output.as_bytes()).map_err(|e| e.to_string())
}

pub fn migrate_legacy(config: &Path, legacy: &Path) -> Result<(), String> {
    if config.exists() || !legacy.exists() { return Ok(()); }
    let mut values = serde_json::to_value(Input::default()).map_err(|e| e.to_string())?;
    for raw in fs::read_to_string(legacy).map_err(|e| e.to_string())?.lines() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with('#') { continue; }
        let Some((key, source)) = line.split_once('=') else { continue; };
        if values.get(key).is_none() { continue; }
        let parts = shell_words::split(&strip_comment(source)).map_err(|_| "Invalid legacy setting")?;
        if parts.len() > 1 { return Err("Legacy setting is not a single value; configure it through the desktop".into()); }
        values[key] = serde_json::Value::String(parts.first().cloned().unwrap_or_default());
    }
    if values["WIFI_CHANNEL"].as_str().unwrap_or("6").parse::<u16>().map_err(|_| "Invalid legacy Wi-Fi channel")? > 14 {
        values["WIFI_BAND"] = "5".into();
    }
    let input: Input = serde_json::from_value(values).map_err(|e| e.to_string())?;
    save(config, &input)
}

fn strip_comment(source: &str) -> String {
    let mut quote = None;
    let mut escaped = false;
    for (index, c) in source.char_indices() {
        if escaped { escaped = false; continue; }
        if c == '\\' && quote != Some('\'') { escaped = true; continue; }
        if Some(c) == quote { quote = None; continue; }
        if quote.is_none() {
            if c == '\'' || c == '"' { quote = Some(c); }
            else if c == '#' { return source[..index].to_owned(); }
        }
    }
    source.to_owned()
}

pub(crate) fn atomic_write(path: &Path, data: &[u8]) -> io::Result<()> {
    let parent = path.parent().ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "Missing parent"))?;
    fs::create_dir_all(parent)?;
    let mut file = tempfile::NamedTempFile::new_in(parent)?;
    file.write_all(data)?;
    file.as_file().sync_all()?;
    file.persist(path).map_err(|e| e.error)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn psk_round_trip_and_redaction() {
        let dir = std::env::temp_dir().join(format!("mm-config-test-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let path = dir.join("config.json");
        let mut value = Input::default();
        value.socks5_addr = "192.0.2.1".into();
        value.downstream_if = "wlan0".into();
        value.downstream_mode = "wifi".into();
        value.wifi_passphrase = "password123".into();
        save(&path, &value).unwrap();
        assert!(!fs::read_to_string(&path).unwrap().contains("password123"));
        assert_eq!(load(&path).unwrap().wifi_psk.len(), 64);
        assert_eq!(load(&path).unwrap().public().wifi_passphrase, "");
        let _ = fs::remove_dir_all(dir);
    }

    #[test]
    fn psk_matches_existing_python_backend() {
        let mut bytes = [0u8; 32];
        pbkdf2_hmac::<Sha1>(b"password", b"IEEE", 4096, &mut bytes);
        let text: String = bytes.iter().map(|b| format!("{b:02x}")).collect();
        assert_eq!(text, "f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e");
    }

    #[test]
    fn legacy_comments_are_data() {
        assert_eq!(strip_comment("'hello # world' # ignored"), "'hello # world' ");
        assert_eq!(strip_comment("safe\\#word # ignored"), "safe\\#word ");
    }
}
