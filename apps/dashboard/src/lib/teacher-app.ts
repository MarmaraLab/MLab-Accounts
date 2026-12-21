"use client"

import { useSyncExternalStore } from "react"
import { toast } from "sonner"

/**
 * The teacher program (ADR 0014): this dashboard in a Windows window of its own (WebView2), which
 * can open stock Veyon's remote-control window for a PC. In a plain browser none of this exists and
 * the dashboard is unchanged. The program answers only this dashboard's own pages; which PCs Veyon
 * then reaches is decided by the room key on the teacher's PC.
 */

interface WebView {
  postMessage(message: unknown): void
  addEventListener(type: "message", listener: (event: MessageEvent) => void): void
}

export interface TeacherApp {
  /** Running inside the program. */
  inApp: boolean
  /** Veyon is installed on this PC. */
  veyon: boolean
  /** Veyon Master is installed on this PC: a teacher PC (ADR 0016). */
  master: boolean
}

const OUTSIDE: TeacherApp = { inApp: false, veyon: false, master: false }
let state = OUTSIDE
let started = false
const listeners = new Set<() => void>()

function webview(): WebView | undefined {
  return (window as { chrome?: { webview?: WebView } }).chrome?.webview
}

function start() {
  if (started) return
  started = true
  const wv = webview()
  if (!wv) return
  wv.addEventListener("message", (event) => {
    const m = event.data as { kind?: string; veyon?: unknown; master?: unknown; ok?: unknown; error?: unknown }
    if (m?.kind === "hello") {
      state = { inApp: true, veyon: m.veyon === true, master: m.master === true }
      listeners.forEach((listener) => listener())
    } else if ((m?.kind === "veyon" || m?.kind === "master") && m.ok === false) {
      toast.error(m.kind === "master" ? "Veyon Master açılamadı" : "Veyon açılamadı", {
        description: typeof m.error === "string" ? m.error : undefined,
      })
    }
  })
  wv.postMessage({ kind: "hello" })
}

function subscribe(listener: () => void) {
  start()
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function useTeacherApp(): TeacherApp {
  return useSyncExternalStore(subscribe, () => state, () => OUTSIDE)
}

/** Starts Veyon Master, with the room's key this teacher PC holds. */
export function openMaster() {
  webview()?.postMessage({ kind: "master" })
}

/** Opens Veyon's own window for a PC, at the address the server gives (`veyonHost`). */
export function openInVeyon(host: string, mode: "control" | "view" = "control") {
  webview()?.postMessage({ kind: "veyon", mode, host })
}
