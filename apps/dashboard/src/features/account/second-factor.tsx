"use client"

/* eslint-disable @next/next/no-img-element -- the QR code is a data: SVG from the server */

import { useState, type FormEvent, type ReactNode } from "react"
import { toast } from "sonner"

import { send, type NewSecondFactor } from "@/lib/api"
import { CodeInput } from "@/components/code-input"
import { PasswordInput } from "@/components/password-input"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Label } from "@/components/ui/label"
import { Spinner } from "@/components/ui/spinner"

interface Props {
  open: boolean
  /** Whether it's on now: the dialog turns it the other way. */
  on: boolean
  onClose: () => void
  onChanged: () => void
}

/** Turns one's own second factor on or off (ADR 0026). The password and the secret live in this dialog only. */
export function SecondFactorDialog(props: Props) {
  // As it was when the dialog opened: the page behind changes before the dialog has gone.
  const [on, setOn] = useState(props.on)
  if (!props.open && on !== props.on) setOn(props.on)
  return (
    <Dialog open={props.open} onOpenChange={(now) => !now && props.onClose()}>
      <DialogContent className="sm:max-w-sm">{on ? <TurnOff {...props} /> : <TurnOn {...props} />}</DialogContent>
    </Dialog>
  )
}

function TurnOn({ onClose, onChanged }: Props) {
  const [password, setPassword] = useState("")
  const [secret, setSecret] = useState<NewSecondFactor | null>(null)
  const [code, setCode] = useState("")
  const { busy, error, run } = useRequest()

  if (!secret)
    return (
      <Form
        title="Doğrulama kodunu aç"
        action="Devam"
        busy={busy}
        error={error}
        onClose={onClose}
        onSubmit={() =>
          run(async () => {
            setSecret(await send<NewSecondFactor>("POST", "/account/second-factor", { password }))
            setPassword("")
          })
        }
      >
        <PasswordField value={password} onChange={setPassword} />
      </Form>
    )

  return (
    <Form
      title="Uygulamayla okutun"
      action="Aç"
      busy={busy}
      error={error}
      onClose={onClose}
      onSubmit={() =>
        run(async () => {
          await send("PUT", "/account/second-factor", { code })
          toast.success("Doğrulama kodu açıldı")
          onChanged()
          onClose()
        })
      }
    >
      <div className="flex flex-col items-center gap-3">
        <img src={secret.svg} alt="Karekod" className="size-52 rounded-md" />
        <a href={secret.uri} className="text-sm underline underline-offset-4 sm:hidden">
          Bu telefondaki uygulamada aç
        </a>
        <p className="text-muted-foreground text-center font-mono text-xs break-all">{secret.secret}</p>
      </div>
      <CodeField value={code} onChange={setCode} />
    </Form>
  )
}

function TurnOff({ onClose, onChanged }: Props) {
  const [password, setPassword] = useState("")
  const [code, setCode] = useState("")
  const { busy, error, run } = useRequest()
  return (
    <Form
      title="Doğrulama kodunu kapat"
      action="Kapat"
      busy={busy}
      error={error}
      onClose={onClose}
      onSubmit={() =>
        run(async () => {
          await send("DELETE", "/account/second-factor", { password, code })
          toast.success("Doğrulama kodu kapatıldı")
          onChanged()
          onClose()
        })
      }
    >
      <PasswordField value={password} onChange={setPassword} />
      <CodeField value={code} onChange={setCode} />
    </Form>
  )
}

export function useRequest() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  async function run(work: () => Promise<void>) {
    setBusy(true)
    setError(null)
    try {
      await work()
    } catch (e) {
      const text = e instanceof Error ? e.message : "bir sorun oluştu"
      setError(text.charAt(0).toLocaleUpperCase("tr") + text.slice(1) + ".")
    } finally {
      setBusy(false)
    }
  }
  return { busy, error, run }
}

export function Form(props: {
  title: string
  action: string
  busy: boolean
  error: string | null
  onClose: () => void
  onSubmit: () => void
  children: ReactNode
}) {
  return (
    <form
      onSubmit={(e: FormEvent) => {
        e.preventDefault()
        props.onSubmit()
      }}
      className="flex min-w-0 flex-col gap-4"
    >
      <DialogHeader>
        <DialogTitle>{props.title}</DialogTitle>
      </DialogHeader>
      {props.children}
      <p role="alert" className="text-destructive text-sm empty:hidden">
        {props.error}
      </p>
      <DialogFooter>
        <Button type="button" variant="outline" disabled={props.busy} onClick={props.onClose}>
          Vazgeç
        </Button>
        <Button type="submit" disabled={props.busy}>
          {props.busy && <Spinner />}
          {props.action}
        </Button>
      </DialogFooter>
    </form>
  )
}

export function PasswordField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <div className="grid gap-2">
      <Label htmlFor="factor-password">Şifreniz</Label>
      <PasswordInput
        id="factor-password"
        autoComplete="current-password"
        autoFocus
        required
        maxLength={128}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </div>
  )
}

export function CodeField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <div className="grid gap-2">
      <Label htmlFor="factor-code">Uygulamadaki 6 haneli kod</Label>
      <CodeInput id="factor-code" minLength={6} value={value} onCode={onChange} />
    </div>
  )
}
