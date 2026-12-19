// The PC server's dashboard API (/api/manage, ADR 0009): its types and a fetch wrapper.
// Same origin as the pages, so the session cookie goes along and nothing else is needed.

export type Role = "admin" | "teacher"
export type ActivityPart = "sessions" | "apps" | "web"
export type ActivityKind = "sign-in" | "sign-out" | "app-open" | "app-close" | "web"

export interface ActivityState {
  on: ActivityPart[]
  allowed: ActivityPart[]
  days: number
}

export interface Me {
  account: string
  name: string
  role: Role
  rooms: string[]
  activity: ActivityState
}

export interface WifiStatus {
  ssid: string | null
  connected: boolean
  radioOn: boolean
  hardwareRadioOn: boolean
}

export interface Pc {
  name: string
  room: string | null
  role: "lab" | "teacher"
  lastSeen: string | null
  online: boolean | null
  agentVersion: string | null
  address: string | null
  users: string[]
  wifi: WifiStatus[]
  wifiLocked: boolean
  offlineMode: boolean
  maintenanceUntil: string | null
}

export interface Room {
  name: string
  pcs: number
  teachers: string[]
}

export interface Person {
  account: string
  name: string
  role: Role
}

export interface CatalogApp {
  id: string
  name: string
  version: string
  type: string
  addedAt: string
  sourceUrl: string
  onPcs: number | null
  ofPcs: number
  /** Online PCs installing this version now. */
  installing: number
  /** PCs whose last try at this version failed. */
  failed: number
  /** Which PCs failed, and why: admins only, empty for teachers. */
  failures: { pc: string; error: string }[]
}

export interface Job {
  id: string
  label: string
  by: string
  state: "queued" | "running" | "done" | "failed"
  message: string
  started: string
  finished: string
  lines: string[]
}

export interface Package {
  id: string
  name: string
  latest: string
  inCatalog: boolean
}

export interface InstalledApp {
  key: string
  name: string
  version: string | null
  publisher: string | null
  packages: Package[]
}

export interface AgentEvent {
  id: string
  at: string
  kind: string
  data: Record<string, unknown>
}

export interface ActivityEntry {
  id: string
  pc: string
  user: string
  at: string
  kind: ActivityKind
  name: string
  detail: string | null
}

export interface ActivityPage extends ActivityState {
  entries: ActivityEntry[]
  limited: boolean
  since: string | null
}

export interface Lookup {
  at: string
  by: string
  query: string
  rows: number
}

export interface Change {
  at: string
  by: string
  action: string
  detail: string
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message)
  }
}

const BASE = "/api/manage"

/** Signs in with the browser's Windows (Kerberos) sign-in, or returns the current session. */
export async function signIn(): Promise<Me> {
  const res = await fetch(`${BASE}/login`, { credentials: "same-origin", cache: "no-store" })
  return parse<Me>(res)
}

export async function signOut(): Promise<void> {
  await fetch(`${BASE}/logout`, { method: "POST", credentials: "same-origin" })
}

/**
 * Calls the API. A session lasts an hour: on 401 it signs in again (without asking, on a school
 * PC) and retries once.
 */
export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const send = () =>
    fetch(`${BASE}${path}`, {
      ...init,
      credentials: "same-origin",
      cache: "no-store",
      headers: {
        ...(init.body ? { "Content-Type": "application/json" } : {}),
        // Changes need this header: a form on another site can't send it.
        ...(init.method && init.method !== "GET" ? { "X-MLab-Dashboard": "1" } : {}),
        ...init.headers,
      },
    })
  let res = await send()
  if (res.status === 401) {
    await signIn()
    res = await send()
  }
  return parse<T>(res)
}

export const fetcher = <T,>(path: string) => api<T>(path)

export const send = <T,>(method: "POST" | "PUT" | "PATCH" | "DELETE", path: string, body?: unknown) =>
  api<T>(path, { method, body: body === undefined ? undefined : JSON.stringify(body) })

async function parse<T>(res: Response): Promise<T> {
  const body = await res.json().catch(() => ({}))
  if (!res.ok) throw new ApiError(res.status, body.error ?? `${res.status} ${res.statusText}`)
  return body as T
}
