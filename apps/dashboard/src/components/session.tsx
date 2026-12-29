"use client"

import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react"
import useSWR, { useSWRConfig } from "swr"
import { KeyRoundIcon, LockKeyholeIcon, LogInIcon, MonitorXIcon, RefreshCwIcon } from "lucide-react"

import { ApiError, fetcher, passwordSignIn, signIn, signOut, windowsSignIn, type Me } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty"
import { Spinner } from "@/components/ui/spinner"

type State =
  | { status: "loading" }
  | { status: "in" }
  | { status: "failed"; error: unknown }
  | { status: "signed-out" }
  | { status: "returned"; problem: string }

/** What the server's ?giris=<code> means, after a password sign-in that didn't finish (ADR 0012). */
const PROBLEMS: Record<string, { title: string; text: string }> = {
  mfa: { title: "Doğrulama kodu gerekli", text: "Şifreden sonra telefonunuzdaki kodu da girin." },
  denied: { title: "Bu hesapla girilemez", text: "Yalnızca öğretmenler ve yöneticiler girebilir." },
  passkey: { title: "Geçiş anahtarı geçersiz", text: "Şifrenizle girip Hesabım sayfasından yenisini ekleyin." },
  app: { title: "Bu uygulamaya girilemez", text: "Hesabınıza açık değil." },
  cancelled: { title: "Giriş yapılmadı", text: "Giriş iptal edildi." },
  unavailable: { title: "Şu an giriş yapılamıyor", text: "Biraz sonra tekrar deneyin." },
  failed: { title: "Giriş tamamlanamadı", text: "Tekrar deneyin." },
}

const SignOutContext = createContext<() => Promise<void>>(async () => {})

/** The signed-in user. Kept in SWR under "/me", so a change (the activity switch) can refresh it. */
export function useMe(): Me {
  const { data } = useSWR<Me>("/me", fetcher, { revalidateOnFocus: false })
  if (!data) throw new Error("useMe outside SessionGate")
  return data
}

export function useSignOut() {
  return useContext(SignOutContext)
}

/**
 * Signs in with the browser's Windows sign-in (Kerberos) before showing anything. School PCs'
 * browsers do it without asking, once the server is in their sign-in allow-list (ADR 0009).
 * Elsewhere, when the server offers it, a button goes to Authelia for a password (ADR 0012). At the
 * public address, another goes to the inside one for the Windows sign-in (ADR 0036): to the same page, or to `inside`
 * where that page has another path there.
 */
export function SessionGate({ children, inside }: { children: ReactNode; inside?: string }) {
  const [state, setState] = useState<State>({ status: "loading" })
  const { mutate } = useSWRConfig()
  // A page can stay open for weeks (ADR 0039): their roles may change meanwhile, or this device may be signed out from another.
  useSWR<Me>(state.status === "in" ? "/me" : null, fetcher, {
    refreshInterval: 10 * 60 * 1000,
    revalidateOnMount: false,
    onError: (error) => {
      if (error instanceof ApiError && error.status === 401) setState({ status: "failed", error })
    },
  })

  const start = useCallback(async (asked = false) => {
    setState({ status: "loading" })
    try {
      const me = await signIn()
      await mutate("/me", me, { revalidate: false })
      setState({ status: "in" })
    } catch (error) {
      // Signed in at another of our sites? It comes back here either way (ADR 0039).
      if (!asked && error instanceof ApiError && error.elsewhere) return passwordSignIn(true)
      setState({ status: "failed", error })
    }
  }, [mutate])

  const end = useCallback(async () => {
    await signOut()
    // First, so that nothing that needs the user is still shown when they're forgotten.
    setState({ status: "signed-out" })
    await mutate(() => true, undefined, { revalidate: false })
  }, [mutate])

  useEffect(() => {
    // Back from a password sign-in that didn't finish: say why, and take the code out of the address.
    const query = new URLSearchParams(window.location.search)
    const problem = query.get("giris")
    if (problem) {
      query.delete("giris")
      window.history.replaceState(null, "", window.location.pathname + (query.size ? `?${query}` : ""))
      // Nobody is signed in at the other sites either.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      if (problem === "none") void start(true)
      else setState({ status: "returned", problem })
      return
    }
    // Sign in once the page has loaded in the browser.
    void start()
  }, [start])

  if (state.status === "in") return <SignOutContext.Provider value={end}>{children}</SignOutContext.Provider>
  return (
    <div className="flex min-h-svh items-center justify-center p-6">
      {state.status === "loading" ? (
        <div className="text-muted-foreground flex items-center gap-3 text-sm">
          <Spinner /> Giriş yapılıyor…
        </div>
      ) : state.status === "signed-out" ? (
        <Gate icon={<LogInIcon />} title="Çıkış yaptınız" action="Yeniden giriş yap" onAction={() => void start()}>
          Okul bilgisayarında Windows hesabınız kullanılır.
        </Gate>
      ) : state.status === "returned" && state.problem === "app" ? (
        <Gate icon={<LockKeyholeIcon />} title={PROBLEMS.app.title} action="Devam" onAction={() => void start()}>
          {PROBLEMS.app.text}
        </Gate>
      ) : state.status === "returned" ? (
        <Gate
          icon={<KeyRoundIcon />}
          title={(PROBLEMS[state.problem] ?? PROBLEMS.failed).title}
          action={state.problem === "denied" ? "Başka hesapla giriş" : "Şifreyle giriş"}
          onAction={() => passwordSignIn()}
          alt={{ label: "Tekrar dene", onClick: () => void start() }}
        >
          {(PROBLEMS[state.problem] ?? PROBLEMS.failed).text}
        </Gate>
      ) : (
        <Failure error={state.error} retry={() => void start()} inside={inside} />
      )}
    </div>
  )
}

function Failure({ error, retry, inside }: { error: unknown; retry: () => void; inside?: string }) {
  const status = error instanceof ApiError ? error.status : 0
  const password = error instanceof ApiError && error.password
  const school = error instanceof ApiError ? error.school : null
  if (status === 401 && password)
    return (
      <Gate
        icon={<LogInIcon />}
        title="Giriş yapın"
        action="Şifreyle giriş"
        onAction={() => passwordSignIn()}
        alt={school ? { label: "Windows hesabımla gir", onClick: () => windowsSignIn(school, inside) } : { label: "Tekrar dene", onClick: retry }}
      >
        {school ? "Windows hesabıyla giriş yalnızca okul bilgisayarlarında çalışır." : "Okul bilgisayarında giriş otomatiktir."}
      </Gate>
    )
  if (status === 401)
    return (
      <Gate icon={<MonitorXIcon />} title="Okul bilgisayarından girin" action="Tekrar dene" onAction={retry}>
        Okul hesabınızla açılmış bir okul bilgisayarı kullanın.
      </Gate>
    )
  if (status === 403)
    return (
      <Gate
        icon={<LockKeyholeIcon />}
        title="Bu hesapla girilemez"
        action="Tekrar dene"
        onAction={retry}
        alt={password ? { label: "Başka hesapla giriş", onClick: () => passwordSignIn() } : undefined}
      >
        {error instanceof Error ? error.message : ""}
      </Gate>
    )
  return (
    <Gate icon={<RefreshCwIcon />} title="Şu an giriş yapılamıyor" action="Tekrar dene" onAction={retry}>
      {error instanceof Error ? error.message : "Bir sorun oluştu."}
    </Gate>
  )
}

function Gate(props: {
  icon: ReactNode
  title: string
  action: string
  onAction: () => void
  alt?: { label: string; onClick: () => void }
  children: ReactNode
}) {
  return (
    <Empty className="max-w-md border">
      <EmptyHeader>
        <EmptyMedia variant="icon">{props.icon}</EmptyMedia>
        <EmptyTitle>{props.title}</EmptyTitle>
        <EmptyDescription>{props.children}</EmptyDescription>
      </EmptyHeader>
      <EmptyContent className="flex-row flex-wrap justify-center gap-2">
        <Button onClick={props.onAction}>{props.action}</Button>
        {props.alt && (
          <Button variant="outline" onClick={props.alt.onClick}>
            {props.alt.label}
          </Button>
        )}
      </EmptyContent>
    </Empty>
  )
}
