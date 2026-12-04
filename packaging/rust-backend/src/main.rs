use micromodem_backend::{protocol, runtime::Runtime};
use std::io::Write;
use std::os::fd::FromRawFd;
use std::os::unix::net::{UnixListener, UnixStream};
use std::time::Duration;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    if std::env::args().skip(1).collect::<Vec<_>>() == ["--migrate-legacy"] {
        micromodem_backend::config::migrate_legacy(
            std::path::Path::new("/etc/micromodem/config.json"),
            std::path::Path::new("/var/lib/micromodem/gateway/.env"))?;
        return Ok(());
    }
    if std::env::var("LISTEN_PID").ok().as_deref() != Some(&std::process::id().to_string())
        || std::env::var("LISTEN_FDS").ok().as_deref() != Some("1") {
        return Err("Requires systemd socket activation".into());
    }
    let mut runtime = Runtime::default();
    runtime.gateway = option_env!("MM_GATEWAY").unwrap_or("/usr/local/libexec/micromodem/micromodem-gateway").into();
    runtime.assets = option_env!("MM_ASSETS").unwrap_or("/usr/share/micromodem/gateway").into();
    runtime.legacy_gateway = option_env!("MM_LEGACY_GATEWAY").unwrap_or("/usr/local/libexec/micromodem/legacy-gateway").into();
    runtime.resolvconf = option_env!("MM_RESOLVCONF").unwrap_or("resolvconf").into();
    runtime.path = option_env!("MM_PATH").unwrap_or("/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin").into();
    // systemd passes exactly one listening fd at 3. No pathname-controlled bind.
    let listener = unsafe { UnixListener::from_raw_fd(3) };
    for incoming in listener.incoming() {
        let mut stream = match incoming { Ok(stream) => stream, Err(error) => { eprintln!("socket accept: {error}"); continue; } };
        let response = match handle(&runtime, &mut stream) {
            Ok(result) => serde_json::json!({ "ok": true, "result": result }),
            Err(error) => serde_json::json!({ "ok": false, "error": error }),
        };
        stream.set_write_timeout(Some(Duration::from_secs(5)))?;
        if let Ok(mut bytes) = serde_json::to_vec(&response) {
            bytes.push(b'\n');
            let _ = stream.write_all(&bytes);
        }
    }
    Ok(())
}

fn handle(runtime: &Runtime, stream: &mut UnixStream) -> Result<String, String> {
    let mut credential = libc::ucred { pid: 0, uid: 0, gid: 0 };
    let mut length = std::mem::size_of::<libc::ucred>() as libc::socklen_t;
    let status = unsafe { libc::getsockopt(stream.as_raw_fd(), libc::SOL_SOCKET, libc::SO_PEERCRED,
        &mut credential as *mut _ as *mut libc::c_void, &mut length) };
    if status != 0 || length as usize != std::mem::size_of::<libc::ucred>() {
        return Err("Could not authenticate local socket peer".into());
    }
    let request = protocol::read_request(stream).map_err(|e| e.to_string())?;
    runtime.dispatch(request)
}

use std::os::fd::AsRawFd;
