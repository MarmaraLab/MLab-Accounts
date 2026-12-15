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
  { part: "sessions", title: "Sign-ins", records: "who signed in to which PC, and when they signed out" },
  { part: "apps", title: "Apps", records: "each app opened and closed, by name and file" },
  { part: "web", title: "Sites", records: "the sites visited, as domain names (eba.gov.tr), with the app used" },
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
          ? "Lab PCs start at their next check-in."
          : `${result.deleted} recorded ${result.deleted === 1 ? "entry was" : "entries were"} deleted.`,
      })
    } catch (e) {
      toast.error("Couldn't switch it", { description: e instanceof Error ? e.message : undefined })
    } finally {
      setBusy(false)
      setPending(null)
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          Recording <Badge variant={state.on.length ? "default" : "secondary"}>{state.on.length ? "on" : "off"}</Badge>
        </CardTitle>
        <CardDescription>
          Lab PCs only, never teacher PCs. Entries are kept {state.days} days. Turning a part off deletes what it
          recorded, at once.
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
                  {allowed ? records : "Locked off on the server (MLAB_PCS_ACTIVITY_ALLOWED)."}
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
              {pending?.on ? `Start recording ${info?.title.toLowerCase()}?` : `Stop recording ${info?.title.toLowerCase()}?`}
            </DialogTitle>
            <DialogDescription>
              {pending?.on
                ? `Every lab PC will record ${info?.records}, per student. Students are minors: turn this on only with the school's written approval, after students have been told (ADR 0008).`
                : `Every ${info?.title.toLowerCase().replace(/s$/, "")} entry recorded so far is deleted now, and lab PCs stop recording.`}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <DialogClose render={<Button variant="outline" />}>Cancel</DialogClose>
            <Button variant={pending?.on ? "default" : "destructive"} onClick={apply} disabled={busy}>
              {pending?.on ? "Start recording" : "Stop and delete"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  )
}
