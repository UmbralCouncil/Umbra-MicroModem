export type Workload = { id: string; label: string; supported: boolean; routed: boolean; reason: string };
export type Config = {
  socks5Addr: string; socks5Port: string; routeHost: boolean;
  downstreamIf: string; ethernetIf: string; mode: "wifi" | "ethernet"; ssid: string;
  passphrase: string; channel: string; country: string; band: "2.4" | "5";
  allowLocalDevices: boolean;
};
export type SetupCheck = { name: string; ready: boolean; detail: string };
export type Client = { ip: string; mac: string; hostname: string; active: boolean; blocked: boolean; sshEnabled: boolean };
export type Interface = { name: string; addresses: string[]; gateway?: string };
export type Proxy = { host: string; port: number; kind: string; source: string };
export type ScanResult = { interfaces: Interface[]; proxies: Proxy[] };
export type Snapshot = { config: Config; setup: SetupCheck[]; clients: Client[]; status: string; running: boolean };

declare global {
  interface Window {
    micromodem: {
      workloads(): Promise<Workload[]>; routeWorkload(target: string, enable: boolean): Promise<string>;
      snapshot(): Promise<Snapshot>; save(config: Config): Promise<string>; scan(): Promise<ScanResult>;
      action(action: string): Promise<string>; device(action: string, mac: string): Promise<string>;
      logs(): Promise<string>; close(): Promise<void>; toggleMaximize(): Promise<boolean>;
    };
  }
}
