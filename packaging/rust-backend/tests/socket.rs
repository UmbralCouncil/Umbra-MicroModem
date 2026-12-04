use std::io::{Read, Write};
use std::os::fd::AsRawFd;
use std::os::unix::net::{UnixListener, UnixStream};
use std::os::unix::process::CommandExt;
use std::process::{Command, Stdio};
use std::time::Duration;

#[test]
fn systemd_fd_serves_one_bounded_rpc() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("control.sock");
    let listener = UnixListener::bind(&path).unwrap();
    let fd = listener.as_raw_fd();
    let binary = env!("CARGO_BIN_EXE_micromodem-helper-rs");
    let mut command = Command::new("/bin/sh");
    command.args(["-c", "LISTEN_PID=$$; export LISTEN_PID; exec \"$1\"", "sh", binary])
        .env("LISTEN_FDS", "1").stdout(Stdio::null()).stderr(Stdio::piped());
    unsafe {
        command.pre_exec(move || {
            if libc::dup2(fd, 3) < 0 { return Err(std::io::Error::last_os_error()); }
            if libc::fcntl(3, libc::F_SETFD, 0) < 0 { return Err(std::io::Error::last_os_error()); }
            Ok(())
        });
    }
    let mut child = command.spawn().unwrap();
    let mut client = UnixStream::connect(&path).unwrap();
    client.set_read_timeout(Some(Duration::from_secs(3))).unwrap();
    client.write_all(b"{\"action\":\"ping\"}\n").unwrap();
    let mut response = String::new();
    client.read_to_string(&mut response).unwrap();
    assert_eq!(serde_json::from_str::<serde_json::Value>(&response).unwrap()["result"], "Ready");
    let mut client = UnixStream::connect(&path).unwrap();
    client.set_read_timeout(Some(Duration::from_secs(3))).unwrap();
    client.write_all(b"{\"action\":\"ping\",\"extra\":1}\n").unwrap();
    let mut response = String::new();
    client.read_to_string(&mut response).unwrap();
    assert_eq!(serde_json::from_str::<serde_json::Value>(&response).unwrap()["ok"], false);
    child.kill().unwrap();
    child.wait().unwrap();
}
