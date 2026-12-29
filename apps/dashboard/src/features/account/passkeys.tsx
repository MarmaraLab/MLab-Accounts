"use client"

import { useState } from "react"
import { useSWRConfig } from "swr"
import { toast } from "sonner"

import { send, type OwnAccount, type Passkey } from "@/lib/api"
import { formatDate } from "@/lib/format"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent } from "@/components/ui/dialog"
import { CodeField, Form, PasswordField, useRequest } from "@/features/account/second-factor"

/** Passkeys (ADR 0039), for the sign-in page's public address and the one inside the school apart. */
export function Passkeys({ passkeys, code }: { passkeys: Passkey[]; code: boolean }) {
  const [asking, setAsking] = useState<Passkey | "new" | null>(null)
  return (
    <section className="mt-8 max-w-2xl" aria-labelledby="passkeys">
      <div className="mb-3 flex min-h-8 flex-wrap items-center justify-between gap-2">
        <h2 id="passkeys" className="font-medium">
          Geçiş anahtarları
        </h2>
        <Button size="sm" variant="outline" onClick={() => setAsking("new")}>
          Ekle
        </Button>
      </div>
      {passkeys.length > 0 && (
        <ul className="divide-y rounded-lg border">
          {passkeys.map((key) => (
            <li key={key.id} className="flex items-center justify-between gap-3 p-4">
              <div className="grid min-w-0 gap-1 text-sm">
                <span className="flex flex-wrap items-center gap-2 font-medium">
                  {key.name} <Badge variant="secondary">{key.public ? "Okul dışı" : "Okul içi"}</Badge>
                </span>
                <span className="text-muted-foreground">{formatDate(key.createdAt)}</span>
              </div>
              <Button size="sm" variant="ghost" aria-label={`${key.name}: sil`} onClick={() => setAsking(key)}>
                Sil
              </Button>
            </li>
          ))}
        </ul>
      )}
      <Dialog open={asking !== null} onOpenChange={(open) => !open && setAsking(null)}>
        <DialogContent className="sm:max-w-sm">
          {asking && <Ask passkey={asking === "new" ? null : asking} code={code} onClose={() => setAsking(null)} />}
        </DialogContent>
      </Dialog>
    </section>
  )
}

/** Adding one goes on at the sign-in page: a passkey belongs to the address it's made at. */
function Ask({ passkey, code: needsCode, onClose }: { passkey: Passkey | null; code: boolean; onClose: () => void }) {
  const { mutate } = useSWRConfig()
  const [password, setPassword] = useState("")
  const [code, setCode] = useState("")
  const { busy, error, run } = useRequest()

  const submit = () =>
    run(async () => {
      if (passkey) {
        const now = await send<OwnAccount>("DELETE", `/account/passkeys/${passkey.id}`, { password })
        await mutate("/account", now, { revalidate: false })
        toast.success("Geçiş anahtarı silindi")
        return onClose()
      }
      const { url } = await send<{ url: string }>("POST", "/account/passkeys", {
        password,
        ...(needsCode ? { code } : {}),
      })
      window.location.assign(url)
      await new Promise(() => {})
    })

  return (
    <Form
      title={passkey ? "Geçiş anahtarını sil" : "Geçiş anahtarı ekle"}
      action={passkey ? "Sil" : "Devam"}
      busy={busy}
      error={error}
      onClose={onClose}
      onSubmit={() => void submit()}
    >
      <PasswordField value={password} onChange={setPassword} />
      {!passkey && needsCode && <CodeField value={code} onChange={setCode} />}
    </Form>
  )
}
