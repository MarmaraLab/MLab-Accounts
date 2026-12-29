"use client"

import { useRef, useState, type ReactNode } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"

import { send, setPhoto, type Me, type OwnAccount } from "@/lib/api"
import { roleLabel } from "@/components/app-shell"
import { OwnPasswordDialog } from "@/components/own-password"
import { PersonAvatar } from "@/components/person-avatar"
import { useMe } from "@/components/session"
import { LoadError, PageHeader } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { Spinner } from "@/components/ui/spinner"
import { Devices } from "@/features/account/devices"
import { Passkeys } from "@/features/account/passkeys"
import { SecondFactorDialog } from "@/features/account/second-factor"
import { squarePhoto } from "@/features/account/photo"

/** One's own photo, password, second factor (ADR 0026) and devices (ADR 0039). */
export function AccountView() {
  const me = useMe()
  const { data, error, mutate } = useSWR<OwnAccount>("/account")
  const [open, setOpen] = useState<"password" | "second-factor" | null>(null)

  return (
    <>
      <PageHeader title="Hesabım" />
      <div className="max-w-2xl divide-y rounded-lg border">
        <PhotoRow me={me} />
        {error ? (
          <div className="p-4">
            <LoadError error={error} />
          </div>
        ) : !data ? (
          <div className="p-4">
            <Skeleton className="h-9 w-full" />
          </div>
        ) : (
          <>
            {data.password && (
              <Row title="Şifre">
                <Button variant="outline" onClick={() => setOpen("password")}>
                  Değiştir
                </Button>
              </Row>
            )}
            {data.secondFactor !== null && (
              <Row
                title="Doğrulama kodu"
                badge={<Badge variant={data.secondFactor ? "default" : "secondary"}>{data.secondFactor ? "Açık" : "Kapalı"}</Badge>}
                note="Şifreyle girişte telefonunuzdaki kod da istenir."
              >
                <Button variant={data.secondFactor ? "outline" : "default"} onClick={() => setOpen("second-factor")}>
                  {data.secondFactor ? "Kapat" : "Aç"}
                </Button>
              </Row>
            )}
          </>
        )}
      </div>
      {data?.passkeys && <Passkeys passkeys={data.passkeys} code={!!data.secondFactor} />}
      <Devices />
      <OwnPasswordDialog open={open === "password"} onClose={() => setOpen(null)} />
      <SecondFactorDialog
        open={open === "second-factor"}
        on={!!data?.secondFactor}
        onClose={() => setOpen(null)}
        onChanged={() => void mutate()}
      />
    </>
  )
}

function Row(props: { title: string; badge?: ReactNode; note?: string; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3 p-4">
      <div className="grid gap-1">
        <h3 className="flex items-center gap-2 text-sm font-medium">
          {props.title} {props.badge}
        </h3>
        {props.note && <p className="text-muted-foreground text-sm">{props.note}</p>}
      </div>
      {props.children}
    </div>
  )
}

function PhotoRow({ me }: { me: Me }) {
  const { mutate } = useSWRConfig()
  const input = useRef<HTMLInputElement>(null)
  const [busy, setBusy] = useState(false)

  async function change(work: () => Promise<Me>) {
    setBusy(true)
    try {
      await mutate("/me", await work(), { revalidate: false })
      await mutate("/photos")
    } catch (e) {
      toast.error("Fotoğraf değiştirilemedi", { description: e instanceof Error ? e.message : undefined })
    } finally {
      setBusy(false)
    }
  }

  async function choose(file: File) {
    let photo: Blob
    try {
      photo = await squarePhoto(file)
    } catch {
      toast.error("Bu dosya fotoğraf olarak açılamadı")
      return
    }
    await change(() => setPhoto(photo))
  }

  return (
    <div className="flex flex-wrap items-center gap-4 p-4">
      <PersonAvatar account={me.account} name={me.name} photo={me.photo} className="size-16 text-lg" />
      <div className="grid min-w-0 flex-1 gap-0.5">
        <span className="truncate font-medium">{me.name}</span>
        <span className="text-muted-foreground truncate font-mono text-sm">{me.account}</span>
        <span className="text-muted-foreground text-sm">{roleLabel(me)}</span>
      </div>
      <div className="flex gap-2">
        <input
          ref={input}
          type="file"
          accept="image/*"
          hidden
          aria-label="Fotoğraf"
          onChange={(e) => {
            const file = e.target.files?.[0]
            e.target.value = ""
            if (file) void choose(file)
          }}
        />
        {me.photo && (
          <Button variant="ghost" disabled={busy} onClick={() => void change(() => send<Me>("DELETE", "/account/photo"))}>
            Kaldır
          </Button>
        )}
        <Button variant="outline" disabled={busy} onClick={() => input.current?.click()}>
          {busy && <Spinner />}
          Fotoğraf seç
        </Button>
      </div>
    </div>
  )
}
