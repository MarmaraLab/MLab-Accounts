"use client"

import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react"
import useSWR, { useSWRConfig } from "swr"
import { LockKeyholeIcon, LogInIcon, MonitorXIcon, RefreshCwIcon } from "lucide-react"

import { ApiError, fetcher, signIn, signOut, type Me } from "@/lib/api"
import { Button } from "@/components/ui/button"
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty"
import { Spinner } from "@/components/ui/spinner"

type State =
  | { status: "loading" }
  | { status: "in" }
  | { status: "failed"; error: unknown }
  | { status: "signed-out" }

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
 */
export function SessionGate({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State>({ status: "loading" })
  const { mutate } = useSWRConfig()

  const start = useCallback(async () => {
    setState({ status: "loading" })
    try {
      const me = await signIn()
      await mutate("/me", me, { revalidate: false })
      setState({ status: "in" })
    } catch (error) {
      setState({ status: "failed", error })
    }
  }, [mutate])

  const end = useCallback(async () => {
    await signOut()
    await mutate(() => true, undefined, { revalidate: false })
    setState({ status: "signed-out" })
  }, [mutate])

  useEffect(() => {
    // Sign in once the page has loaded in the browser.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void start()
  }, [start])

  if (state.status === "in") return <SignOutContext.Provider value={end}>{children}</SignOutContext.Provider>
  return (
    <div className="flex min-h-svh items-center justify-center p-6">
      {state.status === "loading" ? (
        <div className="text-muted-foreground flex items-center gap-3 text-sm">
          <Spinner /> Windows hesabınızla giriş yapılıyor…
        </div>
      ) : state.status === "signed-out" ? (
        <Gate icon={<LogInIcon />} title="Çıkış yaptınız" action="Yeniden giriş yap" onAction={start}>
          Okul bilgisayarında Windows hesabınız kullanılır.
        </Gate>
      ) : (
        <Failure error={state.error} retry={start} />
      )}
    </div>
  )
}

function Failure({ error, retry }: { error: unknown; retry: () => void }) {
  const status = error instanceof ApiError ? error.status : 0
  if (status === 401)
    return (
      <Gate icon={<MonitorXIcon />} title="Okul bilgisayarından girin" action="Tekrar dene" onAction={retry}>
        Okul hesabınızla açılmış bir okul bilgisayarı kullanın.
      </Gate>
    )
  if (status === 403)
    return (
      <Gate icon={<LockKeyholeIcon />} title="Bu hesapla girilemez" action="Tekrar dene" onAction={retry}>
        {error instanceof Error ? error.message : ""}
      </Gate>
    )
  return (
    <Gate icon={<RefreshCwIcon />} title="Şu an giriş yapılamıyor" action="Tekrar dene" onAction={retry}>
      {error instanceof Error ? error.message : "Bir sorun oluştu."}
    </Gate>
  )
}

function Gate(props: { icon: ReactNode; title: string; action: string; onAction: () => void; children: ReactNode }) {
  return (
    <Empty className="max-w-md border">
      <EmptyHeader>
        <EmptyMedia variant="icon">{props.icon}</EmptyMedia>
        <EmptyTitle>{props.title}</EmptyTitle>
        <EmptyDescription>{props.children}</EmptyDescription>
      </EmptyHeader>
      <EmptyContent>
        <Button onClick={props.onAction}>{props.action}</Button>
      </EmptyContent>
    </Empty>
  )
}
