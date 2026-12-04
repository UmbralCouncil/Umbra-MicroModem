import { contextBridge, ipcRenderer } from "electron";
import type { Config } from "../src-web/lib/types";

contextBridge.exposeInMainWorld("micromodem", {
  workloads: () => ipcRenderer.invoke("gateway:workloads"),
  routeWorkload: (target: string, enable: boolean) => ipcRenderer.invoke("gateway:route-workload", target, enable),
  snapshot: () => ipcRenderer.invoke("gateway:snapshot"),
  save: (config: Config) => ipcRenderer.invoke("gateway:save", config),
  scan: () => ipcRenderer.invoke("gateway:scan"),
  action: (action: string) => ipcRenderer.invoke("gateway:action", action),
  device: (action: string, mac: string) => ipcRenderer.invoke("gateway:device", action, mac),
  logs: () => ipcRenderer.invoke("gateway:logs"),
  close: () => ipcRenderer.invoke("window:close"),
  toggleMaximize: () => ipcRenderer.invoke("window:toggle-maximize"),
});
