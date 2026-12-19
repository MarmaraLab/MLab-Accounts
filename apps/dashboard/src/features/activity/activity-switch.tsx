"use client"

import { useState } from "react"
import { useSWRConfig } from "swr"
import { toast } from "sonner"
import { ShieldAlertIcon } from "lucide-react"

import { send, type ActivityPart, type ActivityState } from "@/lib/api"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Switch } from "@/components/ui/switch"

export const PARTS: { part: ActivityPart; title: string; records: string }[] = [
  { part: "sessions", title: "Oturumlar", records: "kim hangi bilgisayarda ne zaman oturum açıp kapattı" },
  { part: "apps", title: "Uygulamalar", records: "açılan ve kapanan uygulamalar" },
  { part: "web", title: "Siteler", records: "ziyaret edilen siteler, alan adı olarak (eba.gov.tr)" },
]

/** The master switch of the activity log (ADR 0008), for admins. */
export function ActivitySwitch({ state }: { state: ActivityState }) {
  const { mutate } = useSWRConfig()
  const [pending, setPending] = useState<{ part: ActivityPart; on: boolean } | null>(null)
  const [busy, setBusy] = useState(false)
  const info = pending && PARTS.find((p) => p.part === pending.part)!

  async function apply() {
    if (!pending) return
    setBusy(true)
    const on = pending.on ? [...state.on, pending.part] : state.on.filter((p) => p !== pending.part)
    try {
      const result = await send<ActivityState & { deleted: number }>("PUT", "/activity/switch", { on })
      await mutate("/me")
      toast.success(pending.on ? `${info?.title} are recorded from now on` : `${info?.title} are no longer recorded`, {
        description: pending.on
          ? undefined
          : `${result.deleted} kayıt silindi.`,
      })
    } catch (e) {
      toast.error("Değiştirilemedi", { description: e instanceof Error ? e.message : undefined })
    } finally {
      setBusy(false)
      setPending(null)
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          Kayıt <Badge variant={state.on.length ? "default" : "secondary"}>{state.on.length ? "açık" : "kapalı"}</Badge>
        </CardTitle>
        <CardDescription>
          Kayıtlar {state.days} gün tutulur. Kapatınca o kayıtlar silinir.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col divide-y">
        {PARTS.map(({ part, title, records }) => {
          const allowed = state.allowed.includes(part)
          return (
            <label key={part} className="flex items-center gap-4 py-3 first:pt-0 last:pb-0">
              <div className="flex-1">
                <div className="text-sm font-medium">{title}</div>
                <div className="text-muted-foreground text-sm">
                  {allowed ? records : "Sunucuda kapatılmış."}
                </div>
              </div>
              <Switch
                checked={state.on.includes(part)}
                disabled={!allowed || busy}
                onCheckedChange={(on) => setPending({ part, on })}
                aria-label={title}
              />
            </label>
          )
        })}
      </CardContent>
      <Dialog open={pending !== null} onOpenChange={(open) => !open && setPending(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              {pending?.on && <ShieldAlertIcon className="size-5 text-amber-600" />}
              {pending?.on ? `${info?.title} kaydı açılsın mı?` : `${info?.title} kaydı kapatılsın mı?`}
            </DialogTitle>
            <DialogDescription>
              {pending?.on
                ? "Öğrenciler reşit değil: yalnızca okulun yazılı onayıyla ve öğrenciler bilgilendirildikten sonra açın."
                : "Şimdiye kadarki kayıtlar silinir."}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <DialogClose render={<Button variant="outline" />}>Vazgeç</DialogClose>
            <Button variant={pending?.on ? "default" : "destructive"} onClick={apply} disabled={busy}>
              {pending?.on ? "Kaydı aç" : "Kapat ve sil"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  )
}
