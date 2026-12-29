// The PC server's dashboard API (/api/manage, ADR 0009) and the Accounts section's API
// (/api/accounts, ADR 0010, passed on to the registry): their types and a fetch wrapper.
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
  /** The lab PC role; null for an account admin who has none. */
  role: Role | null
  rooms: string[]
  activity: ActivityState
  /** on: the Accounts section is set up. Everyone signed in may reset students' passwords; admins do the rest. */
  accounts: { on: boolean; admin: boolean }
  /** The server can show PCs' screens, through Veyon. */
  screens: boolean
  /** The teacher program (ADR 0014) can be downloaded, at TEACHER_APP_DOWNLOAD. */
  teacherApp: boolean
  /** Windows updates wait for a release (ADR 0018). */
  updates: boolean
  /** Files can be shared (ADR 0025). */
  files: boolean
  /** Other apps behind the same sign-in (ADR 0028), at CONNECTED_APP/<id>. */
  apps: { id: string; title: string }[]
  /** When their photo was set (ADR 0026), or null: no photo. */
  photo: string | null
  /** Both kinds of admin: gets what else takes a shell on the server (ADR 0026). */
  master: boolean
  /** Must turn a second factor on first; the server refuses everything else. */
  mustAddSecondFactor: boolean
  /** Commands to PCs and temporary SSH (ADR 0032); usable only while `strong`. */
  remote: boolean
  /** A second factor was given on this device in the last hours (ADR 0039). */
  strong: boolean
}

/** Someone who can sign in, as /master/accounts lists them. */
export interface MasterAccount {
  account: string
  name: string
  role: Role | null
  accounts: boolean
  secondFactor: boolean
  passkey: boolean
  /** The devices they're signed in on. */
  sessions: number
}

export interface MasterAccounts {
  accounts: MasterAccount[]
  /** Who must have a second factor (MLAB_PCS_OIDC_MFA). */
  secondFactorFor: "off" | "admins" | "everyone"
}

/** The accounts with a home folder, by username. */
export interface Homes {
  students: string[]
  staff: string[]
  skipped: string[]
  batch: number
}

/** One's own account (ADR 0026). */
export interface OwnAccount {
  /** The password can be changed here. */
  password: boolean
  /** Whether a password sign-in needs a code; null when the server has no password sign-in. */
  secondFactor: boolean | null
  /** null: as above. */
  passkeys: Passkey[] | null
}

/** A passkey, instead of the password and the code (ADR 0039). */
export interface Passkey {
  id: number
  /** The browser and system it was made in. */
  name: string
  /** It works at the sign-in page's public address; else at the one inside the school. */
  public: boolean
  createdAt: string
}

/** A browser one is signed in in (ADR 0039). */
export interface Device {
  id: string
  /** Its browser and system. */
  label: string
  usedAt: string
  /** Stays signed in. */
  kept: boolean
  current: boolean
}

export interface NewSecondFactor {
  secret: string
  /** otpauth://, which an authenticator app on this device opens. */
  uri: string
  /** The QR code, as a data: URI of an SVG. */
  svg: string
}

export type FileAccess = "public" | "staff" | "admins"

/** A file admins share (ADR 0025). */
export interface SharedFile {
  id: string
  name: string
  size: number
  access: FileAccess
  by: string
  addedAt: string
  /** null: until it's deleted. */
  expiresAt: string | null
  /** false while it's being uploaded; received says how far it is. */
  complete: boolean
  received: number
  downloads: number
  /** Works from anywhere; null when the server has no public address. */
  link: string | null
  /** Works on the school's network, without the internet. */
  schoolLink: string | null
}

export interface SharedFiles {
  files: SharedFile[]
  used: number
  limit: number
  /** The most one request may carry of an upload. */
  piece: number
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
  role: "lab" | "general" | "teacher"
  lastSeen: string | null
  online: boolean | null
  agentVersion: string | null
  address: string | null
  /** Where Veyon reaches it: its last address while fresh, else its DNS name. */
  veyonHost: string
  users: string[]
  wifi: WifiStatus[]
  wifiLocked: boolean
  /** Not everyone may sign in: general PCs (ADR 0029) and teacher PCs (ADR 0034). */
  signInLimited: boolean
  /** Those given it in the dashboard who are Windows administrators there now (ADR 0034). */
  admins: string[]
  offlineMode: boolean
  maintenanceUntil: string | null
}

/** An app the start page lists (ADR 0037). `icon`: a name in features/start/icons.ts. */
export interface StartApp {
  id: string
  title: string
  icon: string
  url: string
}

export interface StartPage {
  apps: StartApp[]
  /** The pinned apps' ids, in their order. */
  pins: string[]
  /** Where "Hesabım" is; null for students, who have none. */
  account: string | null
}

/** The agent the server has for PCs to update themselves to, and who gets it (ADR 0017). */
export interface AgentUpdate {
  version: string | null
  testPcs: string[]
  /** Every PC may have it, not only the test PCs. */
  released: boolean
}

export type UpdateMode = "auto" | "approve"

export interface WindowsUpdate {
  id: string
  title: string
  kb: string | null
  build: string | null
  security: boolean
  firstSeen: string
  /** Days since the server first heard of it. */
  days: number
  /** The PCs that lack it. */
  missing: string[]
  /** What an admin (or, for held, the server) decided; null: the setting decides. */
  state: "released" | "held" | null
  /** Why the server held it. */
  reason: string | null
  /** Every PC may install it, not only the test PCs. */
  everyone: boolean
  /** Until it goes to everyone by itself; null when it won't. */
  daysLeft: number | null
}

export interface WindowsUpdates {
  mode: UpdateMode
  testPcs: string[]
  hours: string
  oldestWaiting: number | null
  pcs: { name: string; build: string | null; restartPending: boolean; behindDays: number | null }[]
  updates: WindowsUpdate[]
}

export interface Room {
  name: string
  pcs: number
  teachers: string[]
}

/** A picture for PCs' desktops (ADR 0035). */
export interface Wallpaper {
  id: string
  name: string
  size: number
  by: string
  addedAt: string
}

export type WallpaperScope = "all" | "role" | "room" | "pc"

export interface Wallpapers {
  pictures: Wallpaper[]
  /** target: the role, the room's or the PC's name; empty for all. */
  uses: { scope: WallpaperScope; target: string; picture: string }[]
}

/** Where someone is a Windows administrator (ADR 0034). */
export interface PcAdmin {
  account: string
  all: boolean
  rooms: string[]
  pcs: string[]
}

export interface Person {
  account: string
  name: string
  role: Role
}

/** A room's offline code now (ADR 0005): students sign in as .\account with it while the DC is out of reach. */
export interface OfflineCode {
  room: string
  /** The prefix and the digits, typed together. */
  code: string
  prefix: string
  secondsLeft: number
  step: number
  account: string
}

/** What an authenticator app scans to show a room's codes: holds the room's secret. */
export interface OfflineEnrollment {
  room: string
  uri: string
  /** The QR code, as a data: URI of an SVG. */
  svg: string
  step: number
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

/** A command an admin sent to a PC (ADR 0032). late: never picked up. lost: picked up, no answer. */
export interface RemoteCommand {
  id: string
  by: string
  script: string
  at: string
  finishedAt: string | null
  state: "waiting" | "running" | "done" | "late" | "lost"
  exitCode: number | null
  output: string
  truncated: boolean
  error: string | null
}

export type RemoteSsh =
  | { state: "opening" | "closing" }
  | { state: "failed"; error: string }
  | { state: "open"; until: string; hostKey: string; address: string; port: number; account: string }

export interface RemoteState {
  ssh: RemoteSsh | null
  sshReady: boolean
  commands: RemoteCommand[]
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

/** Something staff flagged about a student (ADR 0027), kept until it's cleared. */
export interface Flag {
  id: number
  at: string
  by: string
  note: string
  /** The activity log entry it was copied from, if any. */
  activity: string | null
  seen: { at: string; pc: string; kind: ActivityKind; name: string; detail: string | null } | null
}

export interface FlaggedStudent {
  account: string
  entries: Flag[]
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
  /** A room message's text, readable at /messages/<id> while it's kept (7 days). */
  message: number | null
}

// --- Room actions (ADR 0016) ----------------------------------------------------------------

export type RoomAction =
  | "lock"
  | "input-lock"
  | "unlock"
  | "message"
  | "website"
  | "program"
  | "logoff"
  | "reboot"
  | "shutdown"

/** What happened on one PC: done, skipped without asking Veyon, or failed. */
export type ActionResult = "done" | "teacher" | "off" | "nokey" | "empty" | "unreachable" | "failed" | "timeout"

export interface RoomActionOutcome {
  action: RoomAction
  results: { pc: string; result: ActionResult; error?: string }[]
  counts: Partial<Record<ActionResult, number>>
}

/** A program a room action may start: admins keep the list. */
export interface Program {
  id: number
  name: string
  command: string
  addedAt: string
}

/** A program in PCs' Start menus that isn't in the admins' list. */
export interface FoundProgram {
  name: string
  command: string
  pcs: number
}

/** A room message's text: the sender's own, or any for admins. Kept 7 days. */
export interface SentMessage {
  id: number
  at: string
  by: string
  room: string
  text: string
}

// --- Accounts (ADR 0010) ----------------------------------------------------------------------

export type AccountStatus = "active" | "left"
export type StaffRole = "teacher" | "admin"

/** What a search shows: all a teacher gets. */
export interface StudentRow {
  username: string
  name: string
  class: string | null
}

export interface Student extends StudentRow {
  number: string
  given: string
  surname: string
  status: AccountStatus
  leftOn: string | null
  createdYear: number
  /** May sign in to general PCs (ADR 0029). */
  generalPcs: boolean
  /** Neither the files nor the account are deleted (ADR 0030). */
  keepFiles: boolean
}

export interface HistoryItem {
  at: string
  by: string | null
  action: string
  username: string | null
  detail: string | null
}

export interface StudentPage extends Student {
  year: number
  classes: { year: number; class: string }[]
  history: HistoryItem[]
}

export interface StudentList {
  year: number
  students: Student[]
  /** More matched than were sent. */
  more: boolean
}

export interface ClassInfo {
  name: string
  students: number
}

/** A new password, shown once: never stored anywhere. */
export interface Issued {
  username: string
  name: string
  class: string | null
  password: string
}

export interface Outcome {
  created: string[]
  moved: string[]
  reactivated: string[]
  disabled: string[]
  /** Allowed on general PCs, or no longer (ADR 0029). */
  generalPcs: string[]
  /** Accounts and files deleted, marks changed, and numbers changed (ADR 0030). */
  removed: string[]
  kept: string[]
  renumbered: { from: string; to: string }[]
  reset: string[]
  homesDone: number
  reviews: number
  passwords: Issued[]
  /** A printable page of password slips, when any were issued. */
  slips: string | null
  staff?: StaffMember
}

export interface PlanRow {
  username: string | null
  number?: string
  name: string
  class: string | null
}

export interface ImportPreview {
  id: string
  read: number
  skipped: number
  year: number
  partial: boolean
  duplicates: number
  unchanged: number
  create: PlanRow[]
  move: { username: string; name: string; from: string | null; to: string }[]
  reactivate: PlanRow[]
  disable: PlanRow[]
  /** Former students whose number is now someone else's: deleted first. */
  replace: { username: string; name: string; leftOn: string | null; new: string }[]
  review: { number: string; name: string; class: string; reason: string }[]
}

export interface Review {
  id: number
  year: number
  number: string
  name: string
  class: string
  reason: string
  /** "number": the name is known under another number. */
  kind: "name" | "number"
  existing: { username: string; name: string; status: AccountStatus } | null
}

/** Leavers and home folders (ADR 0030). */
export interface Term {
  /** Days until a disabled account is deleted; null: never by itself. */
  leaverDays: number | null
  /** The day each leaver was disabled, without those whose files are kept. */
  leavers: (string | null)[]
  kept: Student[]
  /** Whose files clearing deletes, `batch` at a time. */
  clear: string[]
  batch: number
}

/** What a spreadsheet of students to keep says. */
export interface KeptFile {
  found: Student[]
  unknown: { number: string; name: string }[]
  other: { number: string; name: string; account: string }[]
}

/** A disk in the server. A dead one may have only a name. */
export interface RaidDisk {
  name: string
  model: string
  serial: string
}

/** One of the server's disk arrays. */
export interface RaidArray {
  name: string
  state: "ok" | "rebuilding" | "degraded" | "failed"
  disks: number
  missing: number
  /** How many more disks it can lose. */
  spare: number
  progress: number | null
  working: RaidDisk[]
  broken: RaidDisk[]
}

export interface StaffMember {
  username: string
  given: string
  surname: string
  name: string
  role: StaffRole
  accounts: boolean
  status: AccountStatus
  leftOn: string | null
  createdAt: string
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    /** The server offers password sign-in through Authelia (ADR 0012), on a failed sign-in. */
    readonly password = false,
    /** Where the server is with an upload, when a piece didn't fit there. */
    readonly received: number | null = null,
    /** From outside: the dashboard's address inside the school, where Windows signs people in (ADR 0036). */
    readonly school: string | null = null,
    /** From outside: another of our sites may know this browser (ADR 0039). */
    readonly elsewhere = false,
    /** Which of the server's reasons it is, where a page acts on it. */
    readonly code: string | null = null,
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

/**
 * Signs out. After a password sign-in the server names Authelia's sign-out page, which ends that
 * session too and comes back here; the browser goes there, and this never returns.
 */
export async function signOut(): Promise<void> {
  const res = await fetch(`${BASE}/logout`, { method: "POST", credentials: "same-origin" })
  const body = await res.json().catch(() => ({}))
  if (typeof body.signout === "string") {
    window.location.assign(body.signout)
    await new Promise(() => {})
  }
}

/**
 * Goes to Authelia to sign in with a username and password, then back to this page (ADR 0012). Someone signed in at another
 * of our sites comes back signed in, without Authelia (ADR 0039); `quiet`: only that, else back with ?giris=none.
 */
export function passwordSignIn(quiet = false): void {
  const next = window.location.pathname + window.location.search
  // A server route, not a page of this app: the browser must really load it to go on to Authelia.
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign(`${BASE}/oidc/start?${new URLSearchParams({ next, ...(quiet ? { quiet: "1" } : {}) })}`)
}

/** Signs in again, back to this page: with a passkey, for what takes one used lately (ADR 0039). */
export function signInAgain(): void {
  const next = window.location.pathname + window.location.search
  // eslint-disable-next-line @next/next/no-location-assign-relative-destination
  window.location.assign(`${BASE}/oidc/start?${new URLSearchParams({ next, again: "1" })}`)
}

/** The same page at the dashboard's address inside the school, which signs in with Windows (ADR 0036). */
export function windowsSignIn(school: string, page?: string): void {
  // The address is the server's and always ends before the path, so the path can't lead to another site.
  window.location.assign(school + (page ?? window.location.pathname + window.location.search))
}

/**
 * Calls the API: paths are under /api/manage unless they start with /api/. When the
 * session is over (401) it signs in again (without asking, on a school PC) and retries once.
 */
export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const url = path.startsWith("/api/") ? path : `${BASE}${path}`
  const send = () =>
    fetch(url, {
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

/** Sends a file as the request's body. */
export const upload = <T,>(path: string, file: File) =>
  api<T>(path, { method: "POST", body: file, headers: { "Content-Type": file.type || "application/octet-stream" } })

/**
 * Uploads a file to share (ADR 0025), in pieces: the public address refuses large requests. A piece that fails
 * on the way is sent again, from where the server is.
 */
export async function shareFile(
  file: File, access: FileAccess, days: number | null, piece: number, signal: AbortSignal, progress: (sent: number) => void,
): Promise<SharedFile> {
  let state = await send<SharedFile>("POST", "/files", { name: file.name, size: file.size, access, days })
  try {
    let failures = 0
    while (!state.complete) {
      signal.throwIfAborted()
      progress(state.received)
      try {
        const body = file.slice(state.received, state.received + piece)
        state = await api<SharedFile>(`/files/${state.id}/data?offset=${state.received}`, {
          method: "PUT", body, signal, headers: { "Content-Type": "application/octet-stream" },
        })
        failures = 0
      } catch (e) {
        if (signal.aborted || ++failures > 5) throw e
        if (e instanceof ApiError && e.received !== null) {
          // The last answer was lost: the server has the piece. If it was the last one, the file is there.
          if (e.received === file.size) return { ...state, complete: true, received: file.size }
          state = { ...state, received: e.received }
        } else if (e instanceof ApiError && e.status < 500) throw e
        else await new Promise((resolve) => setTimeout(resolve, 2000 * failures))
      }
    }
    return state
  } catch (e) {
    await send("DELETE", `/files/${state.id}`).catch(() => {})
    throw e
  }
}

/** `at`: when the photo was set, so that a new one isn't taken for the old. */
export const photoUrl = (account: string, at: string) =>
  `${BASE}/photos/${encodeURIComponent(account)}?${new URLSearchParams({ at })}`

export const setPhoto = (photo: Blob) =>
  api<Me>("/account/photo", { method: "PUT", body: photo, headers: { "Content-Type": "image/jpeg" } })

export const wallpaperUrl = (id: string) => `${BASE}/wallpapers/${id}`

export const addWallpaper = (name: string, picture: Blob) =>
  api<Wallpaper>(`/wallpapers?${new URLSearchParams({ name })}`, { method: "POST", body: picture, headers: { "Content-Type": "image/jpeg" } })

export const fileDownload = (id: string) => `${BASE}/files/${encodeURIComponent(id)}/download`

/**
 * A room's offline code and its QR code. They open the room's PCs, so they're fetched when shown and
 * kept only while shown: not in SWR. The server records each look.
 */
export const offlineCode = (room: string) => api<OfflineCode>(`/rooms/${encodeURIComponent(room)}/code`)
export const offlineEnrollment = (room: string) =>
  api<OfflineEnrollment>(`/rooms/${encodeURIComponent(room)}/enroll`)

/** A PC's screen now, as a JPEG; `tick` makes each refresh a new address. */
export const screenUrl = (pc: string, width: number, tick: number) =>
  `${BASE}/pcs/${encodeURIComponent(pc)}/screen?w=${width}&t=${tick}`

/** A PC's screen as it changes (MJPEG), for an <img>. */
/** The teacher program. The browser records this address with the file, and the program takes its
 * server from it (ServerAddress.DownloadPath in teacher-app). */
export const TEACHER_APP_DOWNLOAD = `${BASE}/teacher-app`
/** Sends the browser on to a connected app (ADR 0028), signed in. */
export const CONNECTED_APP = "/api/manage/connected"

export const liveUrl = (pc: string, width: number) => `${BASE}/pcs/${encodeURIComponent(pc)}/live?w=${width}`

/**
 * Runs an action on a room's PCs (ADR 0016), or only on `pcs` when any are given. Answers once every
 * PC has a result, within 30 seconds.
 */
export const roomAction = (room: string, body: { action: RoomAction; pcs?: string[]; text?: string; url?: string; program?: number }) =>
  send<RoomActionOutcome>("POST", `/rooms/${encodeURIComponent(room)}/actions`, body)

/** The Accounts section's API (ADR 0010). */
export const ACCOUNTS = "/api/accounts"

async function parse<T>(res: Response): Promise<T> {
  const body = await res.json().catch(() => ({}))
  if (!res.ok) {
    // A file that can't be read comes back with each problem listed.
    const details = Array.isArray(body.errors) ? `: ${body.errors.slice(0, 5).join("; ")}` : ""
    throw new ApiError(res.status, (body.error ?? `${res.status} ${res.statusText}`) + details, body.password === true,
      typeof body.received === "number" ? body.received : null, typeof body.school === "string" ? body.school : null, body.elsewhere === true, typeof body.code === "string" ? body.code : null)
  }
  return body as T
}
