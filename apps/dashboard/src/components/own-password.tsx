"use client"

import { useState, type FormEvent } from "react"
import { useSWRConfig } from "swr"
import { toast } from "sonner"

import { send } from "@/lib/api"
import { PasswordInput } from "@/components/password-input"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Label } from "@/components/ui/label"
import { Spinner } from "@/components/ui/spinner"

/** Changes the signed-in user's own password, with their current one (ADR 0024). */
export function OwnPasswordDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  return (
    <Dialog open={open} onOpenChange={(now) => !now && onClose()}>
      <DialogContent className="sm:max-w-sm">
        <OwnPasswordForm onClose={onClose} />
      </DialogContent>
    </Dialog>
  )
}

const FIELDS = [
  { name: "password", label: "Şu anki şifre", autoComplete: "current-password" },
  { name: "next", label: "Yeni şifre (en az 7 karakter)", autoComplete: "new-password" },
  { name: "again", label: "Yeni şifre (tekrar)", autoComplete: "new-password" },
] as const

function OwnPasswordForm({ onClose }: { onClose: () => void }) {
  const { mutate } = useSWRConfig()
  const [values, setValues] = useState({ password: "", next: "", again: "" })
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function save(event: FormEvent) {
    event.preventDefault()
    if (values.next !== values.again) return setError("İki şifre aynı değil.")
    setBusy(true)
    setError(null)
    try {
      await send("POST", "/password", { password: values.password, new: values.next })
      toast.success("Şifreniz değişti")
      for (const key of ["/account", "/account/devices"]) void mutate(key) // the others end with the old one
      onClose()
    } catch (e) {
      const text = e instanceof Error ? e.message : "bir sorun oluştu"
      setError(text.charAt(0).toLocaleUpperCase("tr") + text.slice(1) + ".")
      setBusy(false)
    }
  }

  return (
    <form onSubmit={save} className="flex flex-col gap-4">
      <DialogHeader>
        <DialogTitle>Şifre değiştir</DialogTitle>
      </DialogHeader>
      {FIELDS.map((field) => (
        <div key={field.name} className="grid gap-2">
          <Label htmlFor={`own-${field.name}`}>{field.label}</Label>
          <PasswordInput
            id={`own-${field.name}`}
            autoComplete={field.autoComplete}
            required
            minLength={field.name === "next" ? 7 : undefined}
            maxLength={128}
            value={values[field.name]}
            onChange={(e) => setValues({ ...values, [field.name]: e.target.value })}
          />
        </div>
      ))}
      <p role="alert" className="text-destructive text-sm empty:hidden">
        {error}
      </p>
      <DialogFooter>
        <Button type="button" variant="outline" disabled={busy} onClick={onClose}>
          Vazgeç
        </Button>
        <Button type="submit" disabled={busy}>
          {busy && <Spinner />}
          Kaydet
        </Button>
      </DialogFooter>
    </form>
  )
}
