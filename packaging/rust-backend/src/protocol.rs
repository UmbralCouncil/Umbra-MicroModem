//! The fixed RPC vocabulary and bounded, one-request-per-connection framing.
use serde::{Deserialize, Serialize};
use std::io::{self, Read};
use std::os::unix::net::UnixStream;
use std::time::{Duration, Instant};

pub const MAX_REQUEST: usize = 16_384;
pub const REQUEST_DEADLINE: Duration = Duration::from_secs(5);

#[derive(Debug, Deserialize, PartialEq)]
#[serde(tag = "action", deny_unknown_fields)]
pub enum Request {
    #[serde(rename = "ping")]
    Ping,
    #[serde(rename = "status")]
    Status,
    #[serde(rename = "start")]
    Start,
    #[serde(rename = "stop")]
    Stop,
    #[serde(rename = "restart")]
    Restart,
    #[serde(rename = "setup-docker-proxy")]
    SetupDockerProxy,
    #[serde(rename = "read-config")]
    ReadConfig,
    #[serde(rename = "save-config")]
    SaveConfig { values: crate::config::Input },
    #[serde(rename = "docker-check")]
    DockerCheck,
    #[serde(rename = "leases")]
    Leases,
    #[serde(rename = "logs")]
    Logs,
    #[serde(rename = "policies")]
    Policies,
    #[serde(rename = "workloads")]
    Workloads,
    #[serde(rename = "route-workload")]
    RouteWorkload { target: String, enable: bool },
    #[serde(rename = "block")]
    Block { mac: String },
    #[serde(rename = "unblock")]
    Unblock { mac: String },
    #[serde(rename = "enable-ssh")]
    EnableSsh { mac: String },
    #[serde(rename = "disable-ssh")]
    DisableSsh { mac: String },
}

#[derive(Serialize)]
#[serde(untagged)]
pub enum Reply<'a> {
    Ok { ok: bool, result: &'a str },
    Error { ok: bool, error: &'a str },
}

pub fn read_request(stream: &mut UnixStream) -> io::Result<Request> {
    let deadline = Instant::now() + REQUEST_DEADLINE;
    let mut data = Vec::with_capacity(512);
    let mut chunk = [0u8; 4096];
    loop {
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            return Err(io::Error::new(io::ErrorKind::TimedOut, "Request deadline exceeded"));
        }
        stream.set_read_timeout(Some(remaining))?;
        let allowed = chunk.len().min(MAX_REQUEST + 1 - data.len());
        let count = stream.read(&mut chunk[..allowed])?;
        if count == 0 || data.len() + count > MAX_REQUEST {
            return Err(io::Error::new(io::ErrorKind::InvalidData, "Invalid request size"));
        }
        data.extend_from_slice(&chunk[..count]);
        if let Some(index) = data.iter().position(|byte| *byte == b'\n') {
            if index + 1 != data.len() {
                return Err(io::Error::new(io::ErrorKind::InvalidData, "One request per connection required"));
            }
            let value = serde_json::from_slice(&data[..index])
                .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "Unsupported operation or invalid request"))?;
            return parse_request(value);
        }
    }
}

pub fn parse_request(value: serde_json::Value) -> io::Result<Request> {
    let fields = value.as_object().ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "Invalid request"))?;
    let request: Request = serde_json::from_value(value.clone())
        .map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "Unsupported operation or invalid request"))?;
    let extra = match request {
        Request::SaveConfig { .. } => Some("values"),
        Request::RouteWorkload { .. } => Some("target"),
        Request::Block { .. } | Request::Unblock { .. } | Request::EnableSsh { .. } | Request::DisableSsh { .. } => Some("mac"),
        _ => None,
    };
    let valid = fields.len() == 1 + match request { Request::RouteWorkload { .. } => 2, _ => usize::from(extra.is_some()) }
        && fields.contains_key("action")
        && fields.keys().all(|key| key == "action" || Some(key.as_str()) == extra || matches!(request, Request::RouteWorkload { .. }) && key == "enable");
    if !valid { return Err(io::Error::new(io::ErrorKind::InvalidData, "Unsupported operation or invalid request")); }
    Ok(request)
}

pub fn valid_mac(value: &str) -> bool {
    let fields: Vec<_> = value.split(':').collect();
    fields.len() == 6 && fields.iter().all(|part| part.len() == 2 && part.bytes().all(|b| b.is_ascii_hexdigit()))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_unknown_operations_and_shapes() {
        assert!(serde_json::from_str::<Request>(r#"{"action":"shell","cmd":"id"}"#).is_err());
        assert!(parse_request(serde_json::json!({"action":"ping","extra":1})).is_err());
        assert!(serde_json::from_str::<Request>(r#"{"action":"route-workload","target":"x.service"}"#).is_err());
        assert!(!valid_mac("aa:bb:cc:dd:ee:ff;id"));
        assert!(valid_mac("aa:bb:cc:dd:ee:ff"));
    }
    #[test]
    fn enforces_size_and_framing() {
        let (mut client, mut server) = UnixStream::pair().unwrap();
        std::thread::spawn(move || std::io::Write::write_all(&mut client, b"{\"action\":\"ping\"}\nmore").unwrap());
        assert!(read_request(&mut server).is_err());
        let (mut client, mut server) = UnixStream::pair().unwrap();
        std::thread::spawn(move || std::io::Write::write_all(&mut client, format!("{}\n", "x".repeat(MAX_REQUEST)).as_bytes()).unwrap());
        assert!(read_request(&mut server).is_err());
    }
}
