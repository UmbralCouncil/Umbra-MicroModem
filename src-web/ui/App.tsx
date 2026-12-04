import { For, Show, createSignal, onCleanup, onMount } from "solid-js";
import { Activity, Cable, Check, ChevronDown, ChevronRight, CircleAlert, Container, EthernetPort, FileText, Gauge, Laptop, LockKeyhole, Maximize2, Play, RefreshCw, Router, Save, ScanSearch, Settings2, Shield, Square, Unplug, Users, Wifi, X } from "lucide-solid";
import logo from "../../icons/icon.png";
import type { Config, ScanResult, Snapshot, Workload } from "../lib/types";

const sections = [
  { id: "setup", label: "Host setup", icon: Container },
  { id: "uplink", label: "Phone uplink", icon: ScanSearch },
  { id: "configure", label: "Configuration", icon: Settings2 },
  { id: "devices", label: "Devices", icon: Users },
  { id: "route", label: "Route controls", icon: Router },
];

export function App() {
  const [workloadError, setWorkloadError] = createSignal("");
  let workloadRefreshRunning = false;
  const [workloads, setWorkloads] = createSignal<Workload[]>([]);
  const [target, setTarget] = createSignal("");
  const selectedWorkload = () => workloads().find((item) => item.id === target());
  async function refreshWorkloads() {
    if (workloadRefreshRunning) return;
    workloadRefreshRunning = true;
    try {
      const values = await window.micromodem.workloads();
      setWorkloads(values.filter((item) => item.supported || item.routed));
      setWorkloadError("");
      if (target() && !values.some((item) => item.id === target() && (item.supported || item.routed))) setTarget("");
    } catch (error) {
      setWorkloadError(error instanceof Error ? error.message : String(error));
      setWorkloads([]);
      setTarget("");
    } finally { workloadRefreshRunning = false; }
  }
  const [snapshot, setSnapshot] = createSignal<Snapshot>();
  const [config, setConfig] = createSignal<Config>();
  const [scan, setScan] = createSignal<ScanResult>();
  const [notice, setNotice] = createSignal("Ready. Scan, configure, then start the gateway.");
  const [busy, setBusy] = createSignal("");
  const [operationLog, setOperationLog] = createSignal<{ title: string; text: string }>();
  const [logOpen, setLogOpen] = createSignal(false);
  const [active, setActive] = createSignal("setup");

  async function refresh() { const value = await window.micromodem.snapshot(); setSnapshot(value); await refreshWorkloads(); setConfig((current) => current ?? value.config); }
  function showLog(title: string, text: string) { setOperationLog({ title, text }); setLogOpen(true); }
  async function perform(label: string, work: () => Promise<string>) {
    setBusy(label);
    try {
      const result = await work();
      if (result.length > 180 || result.includes("\n")) {
        setNotice(label === "start" ? "Gateway started." : label === "restart" ? "Gateway restarted." : `${label} completed.`);
        showLog(`${label} output`, result);
      } else setNotice(result);
      await refresh();
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e);
      if (message.length > 180 || message.includes("\n")) {
        setNotice(`${label} failed. Open the operation log for details.`);
        showLog(`${label} error`, message);
      } else setNotice(message);
    } finally { setBusy(""); }
  }
  async function save() { const value = config(); if (value) await perform("save", async () => { const result = await window.micromodem.save(value); patch({ passphrase: "" }); return result; }); }
  async function action(value: string) { await perform(value, async () => { if (value !== "stop") { const current = config(); if (current) { await window.micromodem.save(current); patch({ passphrase: "" }); } } return window.micromodem.action(value); }); }
  async function doScan() { setBusy("scan"); setNotice("Scanning candidate networks and proxy protocols..."); try { setScan(await window.micromodem.scan()); setNotice("Network scan complete."); } catch (e) { setNotice(e instanceof Error ? e.message : String(e)); } finally { setBusy(""); } }
  function patch(values: Partial<Config>) { setConfig((current) => current ? { ...current, ...values } : current); }
  function go(id: string) { setActive(id); document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" }); }
  onMount(() => {
    void refresh().catch((e) => setNotice(e.message));
    const interval = window.setInterval(() => { if (!document.hidden && !busy()) void refreshWorkloads(); }, 10_000);
    onCleanup(() => window.clearInterval(interval));
  });

  return <main class="window-shell">
    <header class="titlebar"><span>UMBRA MICROMODEM</span><div class="window-controls"><button onClick={() => void window.micromodem.toggleMaximize()}><Maximize2 size={14}/></button><button class="close" onClick={() => void window.micromodem.close()}><X size={17}/></button></div></header>
    <div class="app-shell">
      <aside class="sidebar">
        <div class="brand"><img src={logo} alt=""/><div><strong>UMBRA</strong><span>MICROMODEM</span></div></div>
        <span class="eyebrow">GATEWAY WORKFLOW</span>
        <nav><For each={sections}>{(item) => <button classList={{ active: active() === item.id }} onClick={() => go(item.id)}><item.icon size={17}/><span>{item.label}</span><ChevronRight size={13}/></button>}</For></nav>
        <footer><span class="eyebrow">LOCAL GATEWAY</span><div classList={{ status: true, running: snapshot()?.running }}><Activity size={13}/>{snapshot()?.running ? "Gateway running" : "Gateway stopped"}</div><small>ROUTED TCP / UDP OVER SOCKS5</small></footer>
      </aside>
      <section class="workspace">
        <header class="hero"><div><span class="eyebrow violet">UMBRA MICROMODEM / CONTROL CENTER</span><h1>Your cellular gateway</h1><p>Turn a phone-hosted proxy into private Ethernet or Wi-Fi.</p></div><Gauge size={34}/></header>
        <div class="notice"><CircleAlert size={17}/><span>{notice()}</span>{busy() && <span class="spinner"/>}<Show when={operationLog()}><button class="log-toggle" onClick={() => setLogOpen(!logOpen())}><FileText size={14}/>{logOpen() ? "Hide log" : "Show log"}</button></Show></div>

        <Panel id="setup" number="01" title="Host readiness" icon={Container}>
          <div class="checks"><For each={snapshot()?.setup ?? []}>{(check) => <div class="check"><span classList={{ indicator: true, good: check.ready }}>{check.ready ? <Check size={13}/> : <CircleAlert size={13}/>}</span><div><strong>{check.name}</strong><small>{check.detail}</small></div></div>}</For></div>
          <div class="actions"><button onClick={() => void perform("proxy", () => window.micromodem.action("setup-docker-proxy"))}><Cable size={15}/>Route Docker</button><button onClick={() => void refresh().catch((e) => setNotice(e.message))}><RefreshCw size={15}/>Recheck</button></div>
        </Panel>

        <Panel id="uplink" number="02" title="Find the phone" icon={ScanSearch}>
          <button class="primary" disabled={busy() === "scan"} onClick={() => void doScan()}><ScanSearch size={16}/>Scan networks</button>
          <div class="discovery"><div><span class="eyebrow">INTERFACES</span><Show when={scan()?.interfaces.length} fallback={<Empty text="No interfaces scanned yet"/>}><For each={scan()?.interfaces}>{(item) => <button class="result" onClick={() => patch({ downstreamIf: item.name })}><EthernetPort size={17}/><span><strong>{item.name}</strong><small>{item.addresses.join(", ") || "No address"}</small></span></button>}</For></Show></div><div><span class="eyebrow">PROXY ENDPOINTS</span><Show when={scan()?.proxies.length} fallback={<Empty text="No proxies discovered yet"/>}><For each={scan()?.proxies}>{(proxy) => <button class="result" onClick={() => patch({ socks5Addr: proxy.host, socks5Port: String(proxy.port) })}><Wifi size={17}/><span><strong>{proxy.host}:{proxy.port}</strong><small>{proxy.kind.replaceAll("_", " ")}</small></span></button>}</For></Show></div></div>
        </Panel>

        <Panel id="configure" number="03" title="Gateway configuration" icon={Settings2}>
          <Show when={config()}>{(c) => <div class="form-grid">
            <Field label="SOCKS5 address" value={c().socks5Addr} change={(v) => patch({ socks5Addr: v })}/><Field label="Port" value={c().socks5Port} change={(v) => patch({ socks5Port: v })}/>
            <label class="toggle-card"><Laptop size={18}/><span><strong>Route this computer</strong><small>Transparent system tunnel</small></span><input type="checkbox" checked={c().routeHost} onChange={(e) => patch({ routeHost: e.currentTarget.checked })}/></label>
            <div class="workload-routing">
              <label><span>Route a running local workload</span><select value={target()} onFocus={() => void refreshWorkloads().catch((e) => setNotice(e.message))} onChange={(e) => setTarget(e.currentTarget.value)}><option value="">Choose a routable service</option><For each={workloads()}>{(item) => <option value={item.id}>{item.label}{item.routed ? " · Routed" : ""}{!item.supported ? " · Unavailable" : ""}</option>}</For></select></label>
              <small>{workloadError() || selectedWorkload()?.reason || (workloads().length ? "Only routable workloads are listed. Standard service routing restarts the service; Waydroid routing keeps it running." : "No routable services found. Standard services need approval; Waydroid needs its container and bridge running.")}</small>
              <div class="actions"><button disabled={!!busy() || !selectedWorkload()?.supported} onClick={() => void perform("workload", () => window.micromodem.routeWorkload(target(), !selectedWorkload()?.routed))}>{selectedWorkload()?.routed ? "Remove route" : target() === "waydroid-container.service" ? "Route Waydroid" : "Apply route (running services restart)"}</button><button onClick={() => void refreshWorkloads().catch((e) => setNotice(e.message))}>Refresh workloads</button></div>
            </div>
            <Field label="Output interface" value={c().downstreamIf} change={(v) => patch({ downstreamIf: v })}/><Field label="Additional Ethernet interface (optional)" value={c().ethernetIf} change={(v) => patch({ ethernetIf: v })}/><label><span>Output mode</span><select value={c().mode} onChange={(e) => patch({ mode: e.currentTarget.value as Config["mode"] })}><option value="wifi">Wi-Fi access point</option><option value="ethernet">Ethernet handoff</option></select></label>
            <Show when={c().mode === "wifi"}><Field label="Network name" value={c().ssid} change={(v) => patch({ ssid: v })}/><Field label="New password (blank keeps saved key)" type="password" value={c().passphrase} change={(v) => patch({ passphrase: v })}/><label><span>Wi-Fi band</span><select value={c().band} onChange={(e) => { const band = e.currentTarget.value as Config["band"]; patch({ band, channel: band === "5" ? "36" : "6" }); }}><option value="2.4">2.4 GHz</option><option value="5">5 GHz</option></select></label><label><span>Channel</span><select value={c().channel} onChange={(e) => patch({ channel: e.currentTarget.value })}><For each={c().band === "5" ? [36,40,44,48,52,56,60,64,100,104,108,112,116,120,124,128,132,136,140,144,149,153,157,161,165,169,173,177] : Array.from({ length: 14 }, (_, i) => i + 1)}>{(channel) => <option value={String(channel)}>{channel}{channel >= 52 && channel <= 144 ? " (DFS)" : ""}</option>}</For></select></label><small class="band-hint">Available channels depend on the adapter and country. DFS channels may take longer to start. Save and restart the gateway to change bands.</small><Field label="Country" value={c().country} change={(v) => patch({ country: v })}/><label class="toggle-card"><Users size={18}/><span><strong>Allow local device connections</strong><small>Lets Wi-Fi devices discover and control each other, including Fire Stick remotes. Save and restart the gateway to apply.</small></span><input type="checkbox" checked={c().allowLocalDevices} onChange={(e) => patch({ allowLocalDevices: e.currentTarget.checked })}/></label></Show>
          </div>}</Show><button class="primary" onClick={() => void save()}><Save size={16}/>Save configuration</button>
        </Panel>

        <Panel id="devices" number="04" title="Connected clients" icon={Users}>
          <Show when={config()?.mode === "wifi" || config()?.ethernetIf} fallback={<Empty text="Ethernet clients are managed by your downstream router."/>}><div class="section-tools"><span>{snapshot()?.clients.length ?? 0} known devices</span><button onClick={() => void refresh().catch((e) => setNotice(e.message))}><RefreshCw size={14}/>Refresh</button></div><Show when={snapshot()?.clients.length} fallback={<Empty text="No DHCP clients found. Start the gateway and connect a device."/>}><div class="device-list"><For each={snapshot()?.clients}>{(client) => <article class="device"><span classList={{ dot: true, online: client.active }}/><div><strong>{client.hostname}</strong><small>{client.ip} / {client.mac}</small></div><button onClick={() => void perform("device", () => window.micromodem.device(client.blocked ? "unblock" : "block", client.mac))}>{client.blocked ? <Unplug size={14}/> : <Shield size={14}/>} {client.blocked ? "Unblock" : "Block"}</button><button onClick={() => void perform("ssh", () => window.micromodem.device(client.sshEnabled ? "disable-ssh" : "enable-ssh", client.mac))}><LockKeyhole size={14}/>SSH {client.sshEnabled ? "on" : "off"}</button></article>}</For></div></Show></Show>
        </Panel>

        <Panel id="route" number="05" title="Route controls" icon={Router}>
          <div class="actions route"><button class="primary" onClick={() => void action("start")}><Play size={15}/>Start gateway</button><button onClick={() => void action("restart")}><RefreshCw size={15}/>Restart</button><button class="danger" onClick={() => void action("stop")}><Square size={13}/>Stop</button><button onClick={() => void refresh().catch((e) => setNotice(e.message))}><RefreshCw size={15}/>Refresh</button><button onClick={() => void window.micromodem.logs().then((value) => showLog("Gateway logs", value)).catch((e) => setNotice(e.message))}><FileText size={15}/>Logs</button></div><pre class="terminal">{snapshot()?.status ?? "Loading gateway status..."}</pre>
        </Panel>
      </section>
    </div>
    <Show when={logOpen() && operationLog()}><section class="log-window" role="dialog" aria-label={operationLog()?.title}><header><div><FileText size={16}/><strong>{operationLog()?.title}</strong></div><button onClick={() => setLogOpen(false)} title="Retract log"><ChevronDown size={17}/><span>Retract</span></button></header><pre>{operationLog()?.text}</pre></section></Show>
  </main>;
}

function Panel(props: { id: string; number: string; title: string; icon: typeof Router; children: unknown }) { return <section class="panel" id={props.id}><header><span class="panel-icon"><props.icon size={18}/></span><div><small>{props.number}</small><h2>{props.title}</h2></div></header><div class="panel-body">{props.children as never}</div></section>; }
function Field(props: { label: string; value: string; change(v: string): void; type?: string }) { return <label><span>{props.label}</span><input type={props.type ?? "text"} value={props.value} onInput={(e) => props.change(e.currentTarget.value)}/></label>; }
function Empty(props: { text: string }) { return <div class="empty"><CircleAlert size={17}/>{props.text}</div>; }
