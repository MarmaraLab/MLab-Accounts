/**
 * The sign-in page's requests (ADR 0024). The page is at Authelia's address, so /api/ here is
 * Authelia's own API, except /api/signin/, which is the PC server's.
 */

/** What the address says is waiting for this sign-in: an app's request, named by Authelia. */
export interface Flow {
  flow?: string
  flowID?: string
}

export type Problem = "wrong" | "blocked" | "staff" | "busy" | "unavailable"

export class SignInError extends Error {
  constructor(readonly problem: Problem) {
    super(problem)
  }
}

async function request(path: string, body?: unknown, headers: Record<string, string> = {}): Promise<Response> {
  try {
    return await fetch(path, {
      method: body === undefined ? "GET" : "POST",
      body: body === undefined ? undefined : JSON.stringify(body),
      headers: { ...(body === undefined ? {} : { "Content-Type": "application/json" }), ...headers },
      credentials: "same-origin",
      cache: "no-store",
    })
  } catch {
    throw new SignInError("unavailable")
  }
}

/** Authelia's answers: {status: "OK", data} or {status: "KO"}, which may come with a 200. */
async function authelia<T>(path: string, body?: unknown): Promise<{ ok: boolean; data?: T }> {
  const res = await request(path, body)
  if (res.status === 429) throw new SignInError("busy")
  if (res.status >= 500 || res.status === 404) throw new SignInError("unavailable")
  const answer = await res.json().catch(() => null)
  return { ok: res.ok && answer?.status === "OK", data: answer?.data }
}

/** 0: nobody, 1: password checked, 2: code checked too. */
export async function level(): Promise<0 | 1 | 2> {
  const { ok, data } = await authelia<{ authentication_level: 0 | 1 | 2 }>("/api/state")
  if (!ok || !data) throw new SignInError("unavailable")
  return data.authentication_level
}

/** Where to go next, or null when a code is needed first. Throws "wrong" for a refused password. */
export async function sendPassword(username: string, password: string, flow: Flow): Promise<string | null> {
  const { ok, data } = await authelia<{ redirect?: string }>("/api/firstfactor", {
    username,
    password,
    keepMeLoggedIn: false,
    ...flow,
  })
  if (!ok) throw new SignInError("wrong")
  return data?.redirect ?? null
}

export async function sendCode(token: string, flow: Flow): Promise<string | null> {
  const { ok, data } = await authelia<{ redirect?: string }>("/api/secondfactor/totp", { token, ...flow })
  if (!ok) throw new SignInError("wrong")
  return data?.redirect ?? null
}

/** Which second factors the account has. */
export async function factors(): Promise<{ code: boolean; key: boolean }> {
  const { ok, data } = await authelia<{ has_totp: boolean; has_webauthn: boolean }>("/api/user/info", {})
  if (!ok || !data) throw new SignInError("unavailable")
  return { code: data.has_totp, key: data.has_webauthn }
}

export async function leave(): Promise<void> {
  await authelia("/api/logout", {})
}

export type TemporaryAnswer = { ok: true } | { ok: false; code: string; message: string }

/**
 * A temporary password, which Authelia refuses: without `next`, asks whether this is one; with it,
 * replaces it.
 */
export async function temporaryPassword(username: string, password: string, next?: string): Promise<TemporaryAnswer> {
  const res = await request(
    "/api/signin/password",
    { username, password, ...(next === undefined ? {} : { new: next }) },
    { "X-MLab-Dashboard": "1" },
  )
  if (res.ok) return { ok: true }
  if (res.status === 429) return { ok: false, code: "blocked", message: "" }
  const answer = await res.json().catch(() => null)
  return { ok: false, code: answer?.code ?? "unavailable", message: answer?.error ?? "" }
}

/** Where the dashboard is, and for how many days a device can stay signed in (0: not offered). */
export async function info(): Promise<{ dashboard: string; keepDays: number }> {
  const res = await request("/api/signin/info")
  const answer = await res.json().catch(() => null)
  if (!res.ok || typeof answer?.dashboard !== "string") throw new SignInError("unavailable")
  return { dashboard: answer.dashboard, keepDays: Number(answer.keepDays) || 0 }
}

/**
 * This device is to stay signed in (ADR 0039): tells the PC server for the sign-in that `redirect` finishes, or gets a word
 * for the one that's still to start. Not worth stopping a sign-in for, so it never throws.
 */
export async function stay(redirect: string | null): Promise<string | null> {
  try {
    const state = redirect && new URL(redirect, window.location.href).searchParams.get("state")
    const res = await request("/api/signin/keep", { keep: true, ...(state ? { state } : {}) }, { "X-MLab-Dashboard": "1" })
    return (await res.json()).k ?? null
  } catch {
    return null
  }
}

/** The dashboard's own way in, which comes back here only if something is still missing. `k`: from `stay`. */
export async function dashboardStart(path: string | null, k: string | null): Promise<string> {
  const query = new URLSearchParams({ ...(path ? { next: path } : {}), ...(k ? { k } : {}) })
  return `${(await info()).dashboard}/api/manage/oidc/start${query.size ? `?${query}` : ""}`
}
