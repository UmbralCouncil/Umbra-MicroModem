import { app, BrowserWindow, ipcMain } from "electron";
import { createConnection } from "node:net";
import { execFile } from "node:child_process";
import { promises as fs } from "node:fs";
import { join, resolve } from "node:path";
import { promisify } from "node:util";
import type { Client, Config, SetupCheck } from "../src-web/lib/types";

const run = promisify(execFile);
const projectRoot = resolve(__dirname, "..");

function privileged(action: string, extra: Record<string, unknown> = {}): Promise<string> {
  return new Promise((resolve, reject) => {
    const socket = createConnection("/run/micromodem/control.sock");
    let data = "";
    socket.setTimeout(310_000, () => socket.destroy(new Error("Gateway request timed out")));
    socket.on("connect", () => socket.write(JSON.stringify({ action, ...extra }) + "\n"));
    socket.on("error", reject);
    socket.on("data", (chunk) => {
      data += chunk.toString();
      if (data.length > 2_000_000) return socket.destroy(new Error("Response too large"));
      if (data.includes("\n")) {
        socket.end();
        try { const reply = JSON.parse(data); reply.ok ? resolve(reply.result) : reject(new Error(reply.error)); }
        catch (error) { reject(error); }
      }
    });
    socket.on("end", () => { if (!data.includes("\n")) reject(new Error("Incomplete helper response")); });
  });
}

const defaults: Record<string, string> = {
  SOCKS5_ADDR: "", SOCKS5_PORT: "8228", ROUTE_HOST: "0",
  DOWNSTREAM_IF: "", ETHERNET_IF: "", DOWNSTREAM_MODE: "wifi", WIFI_SSID: "Umbra MicroModem",
  WIFI_PASSPHRASE: "", WIFI_CHANNEL: "6", WIFI_COUNTRY: "US", WIFI_BAND: "2.4", WIFI_CLIENT_ISOLATION: "1",
};

async function command(file: string, args: string[] = [], options: Record<string, unknown> = {}): Promise<string> {
  try {
    const result = await run(file, args, { maxBuffer: 2_000_000, ...options });
    return `${result.stdout ?? ""}${result.stderr ?? ""}`.trim() || "Command completed.";
  } catch (cause) {
    const error = cause as NodeJS.ErrnoException & { stdout?: string; stderr?: string };
    throw new Error(`${error.stderr ?? ""}${error.stdout ?? ""}`.trim() || error.message);
  }
}

async function exists(commandName: string): Promise<boolean> {
  try { await run("/bin/sh", ["-c", "command -v \"$1\" >/dev/null 2>&1", "sh", commandName]); return true; }
  catch { return false; }
}

async function envValues(): Promise<Record<string, string>> {
  const values = { ...defaults };
  Object.assign(values, JSON.parse(await privileged("read-config")));
  return values;
}

function publicConfig(values: Record<string, string>): Config {
  return {
    socks5Addr: values.SOCKS5_ADDR ?? "", socks5Port: values.SOCKS5_PORT ?? "8228",
    routeHost: values.ROUTE_HOST === "1",
    downstreamIf: values.DOWNSTREAM_IF ?? "", ethernetIf: values.ETHERNET_IF ?? "", mode: values.DOWNSTREAM_MODE === "ethernet" ? "ethernet" : "wifi",
    ssid: values.WIFI_SSID ?? "Umbra MicroModem", passphrase: values.WIFI_PASSPHRASE ?? "",
    channel: values.WIFI_CHANNEL ?? "6", country: values.WIFI_COUNTRY ?? "US", band: values.WIFI_BAND === "5" ? "5" : "2.4",
    allowLocalDevices: values.WIFI_CLIENT_ISOLATION === "0",
  };
}

function validate(config: Config): void {
  if (!/^[0-9a-fA-F:.]+$/.test(config.socks5Addr)) throw new Error("Proxy address must be an IP address.");
  const port = Number(config.socks5Port); if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error("Proxy port must be between 1 and 65535.");
  for (const [name, value] of [["output interface", config.downstreamIf]] as const) {
    if (!/^[A-Za-z0-9_.:-]+$/.test(value)) throw new Error(`${name} is invalid.`);
  }
  if (config.ethernetIf && (!/^[A-Za-z0-9_.:-]+$/.test(config.ethernetIf) || config.ethernetIf === config.downstreamIf)) throw new Error("Ethernet device interface must differ from the main output.");
  if (config.mode === "wifi" && (config.passphrase.length > 0 && (config.passphrase.length < 8 || config.passphrase.length > 63))) throw new Error("Wi-Fi password must contain 8 to 63 characters.");
  if (!/^\d+$/.test(config.channel) || Number(config.channel) < 1 || Number(config.channel) > 196) throw new Error("Wi-Fi channel is invalid.");
  if (!/^[A-Za-z]{2}$/.test(config.country)) throw new Error("Country must be a two-letter code.");
  for (const value of Object.values(config)) if (typeof value === "string" && /[\n\r\0]/.test(value)) throw new Error("A setting contains an unsupported character.");
}

async function saveConfig(config: Config): Promise<string> {
  validate(config);
  const updates: Record<string, string> = {
    SOCKS5_ADDR: config.socks5Addr, SOCKS5_PORT: config.socks5Port, ROUTE_HOST: config.routeHost ? "1" : "0",
    DOWNSTREAM_IF: config.downstreamIf, ETHERNET_IF: config.ethernetIf, DOWNSTREAM_MODE: config.mode,
    WIFI_SSID: config.ssid, WIFI_PASSPHRASE: config.passphrase, WIFI_CHANNEL: config.channel,
    WIFI_COUNTRY: config.country.toUpperCase(), WIFI_BAND: config.band,
    WIFI_CLIENT_ISOLATION: config.allowLocalDevices ? "0" : "1",
  };
  return privileged("save-config", { values: updates });
}

async function setupChecks(values: Record<string, string>): Promise<SetupCheck[]> {
  const docker = await exists("docker"); const helper = await privileged("ping").then(() => true).catch(() => false);
  let access = false, compose = false, proxy = false;
  if (docker) {
    try { await privileged("docker-check"); access = true; } catch { /* unavailable */ }
    try { await run("docker", ["compose", "version"]); compose = true; } catch { try { await run("docker-compose", ["version"]); compose = true; } catch { /* unavailable */ } }
    try { const out = await run("systemctl", ["show", "--property=Environment", "docker.service"]); proxy = out.stdout.includes(`http://${values.SOCKS5_ADDR}:${values.SOCKS5_PORT}`); } catch { /* unavailable */ }
  }
  return [
    { name: "Docker CLI", ready: docker, detail: docker ? "Installed" : "Not installed" },
    { name: "Docker daemon access", ready: access, detail: access ? "Helper can reach Docker" : "Daemon stopped or permission denied" },
    { name: "Docker SOCKS5 route", ready: proxy, detail: proxy ? "Configured" : "Not routed through the phone proxy" },
    { name: "Docker Compose", ready: compose, detail: compose ? "Compose available" : "Compose unavailable" },
    { name: "TUN device", ready: await fs.access("/dev/net/tun").then(() => true).catch(() => false), detail: "/dev/net/tun" },
    { name: "Host networking tools", ready: await exists("ip") && await exists("nft"), detail: "Requires iproute2 and nftables" },
    { name: "Privileged gateway socket", ready: helper, detail: "/run/micromodem/control.sock (micromodem group required)" },
    { name: "Gateway configuration", ready: helper, detail: "/etc/micromodem/config.json" },
  ];
}

function validMac(value: string): boolean { return /^(?:[0-9a-f]{2}:){5}[0-9a-f]{2}$/i.test(value); }
async function clients(values: Record<string, string>): Promise<Client[]> {
  const policies = JSON.parse(await privileged("policies").catch(() => "{}"));
  const readSet = (name: string) => new Set<string>((policies[name] ?? "").split(/\s+/).map((v: string) => v.toLowerCase()).filter(validMac));
  const blocked = readSet("blocked-clients"), ssh = readSet("ssh-clients");
  const devices = new Map<string, Client>();
  try { for (const line of (await privileged("leases")).split("\n")) { const f = line.trim().split(/\s+/); if (f.length >= 4 && validMac(f[1])) { const mac = f[1].toLowerCase(); devices.set(mac, { mac, ip: f[2], hostname: f[3] === "*" ? "Unnamed device" : f[3], active: false, blocked: blocked.has(mac), sshEnabled: ssh.has(mac) }); } } } catch { /* gateway stopped */ }
  for (const deviceIf of [values.DOWNSTREAM_IF, values.ETHERNET_IF]) if (deviceIf) try { for (const line of (await command("ip", ["neigh", "show", "dev", deviceIf])).split("\n")) { const f = line.trim().split(/\s+/), at = f.indexOf("lladdr"); if (at > 0 && validMac(f[at + 1])) { const mac = f[at + 1].toLowerCase(), found = devices.get(mac); const active = !/FAILED|INCOMPLETE/.test(line); devices.set(mac, { mac, ip: f[0], hostname: found?.hostname ?? "Unnamed device", active, blocked: blocked.has(mac), sshEnabled: ssh.has(mac) }); } } } catch { /* no neighbors */ }
  return [...devices.values()].sort((a, b) => Number(b.active) - Number(a.active) || a.ip.localeCompare(b.ip));
}

async function status(): Promise<string> { try { return await privileged("status"); } catch (error) { return (error as Error).message; } }
ipcMain.handle("gateway:workloads", async () => JSON.parse(await privileged("workloads")));
ipcMain.handle("gateway:route-workload", (_event, target: string, enable: boolean) => privileged("route-workload", { target, enable }));
ipcMain.handle("gateway:snapshot", async () => { const values = await envValues(); const state = await status(); return { config: publicConfig(values), setup: await setupChecks(values), clients: await clients(values), status: state, running: state.includes("micromodem-tunnel") && !state.includes("not running") }; });
ipcMain.handle("gateway:save", (_event, config: Config) => saveConfig(config));
ipcMain.handle("gateway:action", async (_event, action: string) => { if (!new Set(["start", "stop", "restart", "setup-docker", "setup-linux-docker", "setup-docker-proxy"]).has(action)) throw new Error("Unsupported action."); return privileged(action); });
ipcMain.handle("gateway:device", async (_event, action: string, mac: string) => { if (!new Set(["block", "unblock", "enable-ssh", "disable-ssh"]).has(action) || !validMac(mac)) throw new Error("Invalid device action."); return privileged(action, { mac }); });
ipcMain.handle("gateway:scan", async () => { const scanner = process.env.MICROMODEM_SCANNER ?? join(projectRoot, "bin", "micromodem"); return JSON.parse(await command(scanner, ["scan", "--json"])); });
ipcMain.handle("gateway:logs", () => privileged("logs"));
ipcMain.handle("window:close", (event) => BrowserWindow.fromWebContents(event.sender)?.close());
ipcMain.handle("window:toggle-maximize", (event) => { const window = BrowserWindow.fromWebContents(event.sender); if (!window) return false; window.isMaximized() ? window.unmaximize() : window.maximize(); return window.isMaximized(); });

function createWindow(): void {
  const window = new BrowserWindow({ width: 1220, height: 820, minWidth: 900, minHeight: 620, frame: false, backgroundColor: "#070707", title: "Umbra MicroModem", icon: join(projectRoot, "icons", "icon.png"), webPreferences: { preload: join(__dirname, "preload.cjs"), contextIsolation: true, nodeIntegration: false, sandbox: true } });
  window.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  window.webContents.on("will-navigate", (event) => event.preventDefault());
  window.webContents.session.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
  window.setMenuBarVisibility(false);
  const url = process.env.VITE_DEV_SERVER_URL; if (url) void window.loadURL(url); else void window.loadFile(join(__dirname, "../dist/index.html"));
}
app.whenReady().then(() => { createWindow(); app.on("activate", () => { if (!BrowserWindow.getAllWindows().length) createWindow(); }); });
app.on("window-all-closed", () => { if (process.platform !== "darwin") app.quit(); });
