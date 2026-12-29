"use client"

import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react"
import Image from "next/image"
import { KeyRoundIcon } from "lucide-react"

import {
  addPasskey,
  dashboardStart,
  factors,
  info,
  leave,
  level,
  passkeyOwner,
  passkeysWork,
  sendCode,
  sendPasskey,
  sendPassword,
  SignInError,
  stay,
  temporaryPassword,
  type Flow,
  type Problem,
} from "@/lib/signin"
import { CodeInput } from "@/components/code-input"
import { PasswordInput } from "@/components/password-input"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Spinner } from "@/components/ui/spinner"

type Step = "loading" | "password" | "code" | "new" | "none" | "down" | "add"

const PROBLEMS: Record<Problem, string> = {
  wrong: "Kullanıcı adı veya şifre yanlış.",
  blocked: "Çok fazla yanlış deneme. 10 dakika sonra tekrar deneyin.",
  staff: "Okul dışından yalnızca öğretmenler ve yöneticiler girebilir.",
  busy: "Çok fazla deneme. Biraz sonra tekrar deneyin.",
  unavailable: "Şu an giriş yapılamıyor. Biraz sonra tekrar deneyin.",
  passkey: "Geçiş anahtarı kullanılamadı.",
  expired: "Süre doldu. Hesabım sayfasından yeniden başlayın.",
}

const TITLES: Record<Exclude<Step, "loading">, string> = {
  password: "Giriş yapın",
  code: "Doğrulama kodu",
  new: "Yeni şifre belirleyin",
  none: "Doğrulama kodu gerekli",
  down: "Şu an giriş yapılamıyor",
  add: "Geçiş anahtarı ekle",
}

const go = (address: string) => window.location.assign(address)

/** Authelia's own page, for what this one doesn't do. */
function autheliaPage(path = "/") {
  const query = new URLSearchParams(window.location.search)
  query.set("authelia", "1")
  window.location.replace(`${path}?${query}`)
}

function flowOf(query: URLSearchParams): Flow {
  const flow = query.get("flow")
  const id = query.get("flow_id")
  return flow && id ? { flow, flowID: id } : {}
}

const problemOf = (error: unknown): Problem => (error instanceof SignInError ? error.problem : "unavailable")

/**
 * The password sign-in's page, in front of Authelia (ADR 0024). Authelia checks the password and the
 * code; a temporary password, which it can't, is replaced through the PC server.
 */
export function SignIn() {
  const [step, setStep] = useState<Step>("loading")
  const [flow, setFlow] = useState<Flow>({})
  const [username, setUsername] = useState("")
  const [password, setPassword] = useState("")
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [keep, setKeep] = useState(false)
  const [offered, setOffered] = useState({ keep: false, passkey: false })
  const [ticket, setTicket] = useState("")

  /**
   * After a right password or code: on to the app, or to the dashboard if no app asked. The dashboard knows who
   * needs a code, not Authelia, and sends them back here with ?kod=1 for it (ADR 0026).
   */
  const next = useCallback(async (redirect: string | null, waiting: Flow, keep: boolean, passkey = false) => {
    const query = new URLSearchParams(window.location.search)
    if (!passkey && (await level()) === 1 && (query.has("kod") || (!redirect && waiting.flow))) {
      const has = await factors()
      if (has.code) return setStep("code")
      if (has.key) return autheliaPage("/2fa/webauthn")
      return setStep("none")
    }
    // `k`: they chose to stay signed in before the code was asked for.
    const k = keep ? (query.get("k") ?? (await stay(redirect))) : null
    go(redirect ?? (await dashboardStart(query.get("next"), k)))
  }, [])

  useEffect(() => {
    // The dashboard serves this file too, at /giris/, where there's no Authelia behind it.
    if (window.location.pathname !== "/") return window.location.replace("/")
    const query = new URLSearchParams(window.location.search)
    // From "Hesabım", to make a passkey: it belongs to the address of the page it's made on, which is this one.
    const adding = new URLSearchParams(window.location.hash.slice(1)).get("anahtar")
    if (adding) {
      window.history.replaceState(null, "", window.location.pathname)
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setTicket(adding)
      passkeyOwner(adding)
        .then(setUsername, (e) => setError(PROBLEMS[problemOf(e)]))
        .finally(() => setStep("add"))
      return
    }
    // Only an app's ordinary sign-in is handled here.
    if (["subflow", "user_code", "rd"].some((name) => query.has(name))) return autheliaPage()
    const waiting = flowOf(query)
    void (async () => {
      try {
        // Without the PC server the password still works, for the apps that ask Authelia by themselves.
        const [now, { keepDays, passkeys }] = await Promise.all([
          level(),
          info().catch(() => ({ keepDays: 0, passkeys: false })),
        ])
        setFlow(waiting)
        setOffered({ keep: keepDays > 0, passkey: passkeys && passkeysWork() })
        setKeep(query.has("k"))
        if (now === 0) setStep("password")
        else await next(null, waiting, query.has("k"))
      } catch {
        setStep("down")
      }
    })()
  }, [next])

  /** Runs one request at a time; on success the page usually leaves, so the button stays busy. */
  async function run(work: () => Promise<boolean | void>) {
    setBusy(true)
    setError(null)
    try {
      if ((await work()) === false) setBusy(false)
    } catch (e) {
      setError(PROBLEMS[problemOf(e)])
      setBusy(false)
    }
  }

  const signIn = (event: FormEvent) => {
    event.preventDefault()
    void run(async () => {
      try {
        await next(await sendPassword(username.trim(), password, flow), flow, keep)
        return false
      } catch (e) {
        if (problemOf(e) !== "wrong") throw e
      }
      // Authelia refuses a temporary password like a wrong one.
      const answer = await temporaryPassword(username.trim(), password)
      if (answer.ok) setStep("new")
      // Right, not temporary, and still refused: Authelia is keeping this account out for a while.
      else throw new SignInError(answer.code === "permanent" ? "blocked" : problemFrom(answer.code))
      return false
    })
  }

  const signInWithKey = () =>
    run(async () => {
      await next(await sendPasskey(flow), flow, keep, true)
      return false
    })

  const toAccount = async () => go(`${(await info()).dashboard}/account/`)

  const makePasskey = () =>
    run(async () => {
      await addPasskey(ticket)
      await toAccount()
    })

  const saveNew = (value: string) =>
    run(async () => {
      const answer = await temporaryPassword(username.trim(), password, value)
      if (!answer.ok) {
        setError(answer.message ? sentence(answer.message) : PROBLEMS[problemFrom(answer.code)])
        return false
      }
      setPassword(value)
      try {
        await next(await sendPassword(username.trim(), value, flow), flow, keep)
      } catch (e) {
        // The new password is set; only the sign-in after it failed.
        setPassword("")
        setStep("password")
        setError(problemOf(e) === "wrong" ? "Şifreniz değişti. Yeni şifrenizle girin." : PROBLEMS[problemOf(e)])
      }
      return false
    })

  const checkCode = (code: string) =>
    run(async () => {
      try {
        await next(await sendCode(code, flow), flow, keep)
      } catch (e) {
        if (problemOf(e) !== "wrong") throw e
        if ((await level()) === 0) {
          setPassword("")
          setStep("password")
          setError("Süre doldu. Yeniden girin.")
        } else setError("Kod yanlış.")
      }
      return false
    })

  const restart = () =>
    run(async () => {
      await leave()
      setPassword("")
      setStep("password")
      return false
    })

  if (step === "loading")
    return (
      <Frame>
        <Spinner className="text-muted-foreground mx-auto size-5" />
      </Frame>
    )

  return (
    <Frame>
      <Card className="w-full">
        <CardHeader>
          <CardTitle>
            <h1>{TITLES[step]}</h1>
          </CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {step === "password" && (
            <form onSubmit={signIn} className="flex flex-col gap-4">
              <div className="grid gap-2">
                <Label htmlFor="username">Kullanıcı adı</Label>
                <Input
                  id="username"
                  name="username"
                  autoComplete="username"
                  autoCapitalize="none"
                  autoCorrect="off"
                  spellCheck={false}
                  autoFocus
                  required
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                />
              </div>
              <div className="grid gap-2">
                <Label htmlFor="password">Şifre</Label>
                <PasswordInput
                  id="password"
                  name="password"
                  autoComplete="current-password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>
              {offered.keep && (
                <Label className="font-normal">
                  <Checkbox checked={keep} onCheckedChange={(on) => setKeep(on === true)} />
                  Bu cihazda oturumum açık kalsın
                </Label>
              )}
              <Problem text={error} />
              <Submit busy={busy}>Giriş yap</Submit>
              {offered.passkey && (
                <Button type="button" variant="outline" disabled={busy} onClick={() => void signInWithKey()}>
                  <KeyRoundIcon /> Geçiş anahtarıyla gir
                </Button>
              )}
            </form>
          )}
          {step === "code" && <CodeForm busy={busy} error={error} onCode={checkCode} />}
          {step === "new" && <NewPasswordForm username={username.trim()} busy={busy} error={error} onSave={saveNew} />}
          {step === "none" && (
            <>
              <p className="text-muted-foreground">Bu hesapta kayıtlı uygulama yok. Bir yöneticiye başvurun.</p>
              <Problem text={error} />
            </>
          )}
          {step === "add" && (
            <>
              {username && <p className="font-mono">{username}</p>}
              <Problem text={error} />
              {username && (
                <Button disabled={busy || !passkeysWork()} onClick={() => void makePasskey()}>
                  {busy ? <Spinner /> : <KeyRoundIcon />} Ekle
                </Button>
              )}
              <Button variant="ghost" disabled={busy} onClick={() => void run(toAccount)}>
                {username ? "Vazgeç" : "Hesabım"}
              </Button>
            </>
          )}
          {step === "down" && <Button onClick={() => window.location.reload()}>Tekrar dene</Button>}
          {(step === "code" || step === "none") && (
            <Button variant="ghost" disabled={busy} onClick={() => void restart()}>
              Başka hesapla giriş
            </Button>
          )}
        </CardContent>
      </Card>
    </Frame>
  )
}

function problemFrom(code: string): Problem {
  return code in PROBLEMS ? (code as Problem) : "unavailable"
}

const sentence = (text: string) => text.charAt(0).toLocaleUpperCase("tr") + text.slice(1) + "."

function Frame({ children }: { children: ReactNode }) {
  return (
    <main className="bg-muted/40 flex min-h-svh flex-col items-center justify-center p-6">
      <div className="flex w-full max-w-sm flex-col items-center gap-6">
        <div className="flex items-center gap-3">
          {/* MLab's, or the school's (MLAB_LOGO): deploy/web/nginx.conf has it. */}
          <Image src="/logo.png" alt="" width={40} height={40} className="size-10 rounded-lg object-contain" priority />
          <span className="text-xl font-semibold">MLab</span>
        </div>
        {children}
      </div>
    </main>
  )
}

function Problem({ text }: { text: string | null }) {
  return (
    <p role="alert" className="text-destructive text-sm empty:hidden">
      {text}
    </p>
  )
}

function Submit({ busy, children }: { busy: boolean; children: ReactNode }) {
  return (
    <Button type="submit" disabled={busy}>
      {busy && <Spinner />}
      {children}
    </Button>
  )
}

function CodeForm(props: { busy: boolean; error: string | null; onCode: (code: string) => Promise<void> }) {
  const [code, setCode] = useState("")
  const input = useRef<HTMLInputElement>(null)

  async function send(value: string) {
    await props.onCode(value)
    setCode("")
    input.current?.focus()
  }

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        if (code.length === 6) void send(code)
      }}
      className="flex flex-col gap-4"
    >
      <div className="grid gap-2">
        <Label htmlFor="code">Telefonunuzdaki 6 haneli kod</Label>
        <CodeInput
          ref={input}
          id="code"
          autoFocus
          readOnly={props.busy}
          value={code}
          onCode={(digits) => {
            setCode(digits)
            if (digits.length === 6 && !props.busy) void send(digits)
          }}
        />
      </div>
      <Problem text={props.error} />
      <Submit busy={props.busy}>Doğrula</Submit>
    </form>
  )
}

function NewPasswordForm(props: {
  username: string
  busy: boolean
  error: string | null
  onSave: (password: string) => Promise<void>
}) {
  const [value, setValue] = useState("")
  const [again, setAgain] = useState("")
  const [mismatch, setMismatch] = useState(false)

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault()
        setMismatch(value !== again)
        if (value === again) void props.onSave(value)
      }}
      className="flex flex-col gap-4"
    >
      {/* For password managers: whose new password this is. */}
      <input type="text" name="username" autoComplete="username" value={props.username} readOnly hidden />
      <div className="grid gap-2">
        <Label htmlFor="new">Yeni şifre (en az 7 karakter)</Label>
        <PasswordInput
          id="new"
          name="new"
          autoComplete="new-password"
          autoFocus
          required
          minLength={7}
          maxLength={128}
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
      </div>
      <div className="grid gap-2">
        <Label htmlFor="again">Yeni şifre (tekrar)</Label>
        <PasswordInput
          id="again"
          name="again"
          autoComplete="new-password"
          required
          value={again}
          onChange={(e) => setAgain(e.target.value)}
        />
      </div>
      <Problem text={mismatch ? "İki şifre aynı değil." : props.error} />
      <Submit busy={props.busy}>Kaydet ve gir</Submit>
    </form>
  )
}
