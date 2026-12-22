"use client"

import { useState } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"

import { send, type AgentUpdate, type Pc } from "@/lib/api"
import { plural } from "@/lib/format"
import { LoadError } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Dialog, DialogClose, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Spinner } from "@/components/ui/spinner"

const PATH = "/agent-update"

/** Rolls the server's agent out (ADR 0017), for admins: to the test PCs first, then to every PC. */
export function AgentUpdateDialog({ pcs, onClose }: { pcs: Pc[]; onClose: () => void }) {
  const { mutate } = useSWRConfig()
  const { data, error } = useSWR<AgentUpdate>(PATH)
  const [busy, setBusy] = useState(false)

  async function change(body: { testPcs?: string[]; release?: string | null }, done?: string) {
    setBusy(true)
    try {
      await mutate(PATH, await send<AgentUpdate>("PUT", PATH, body), { revalidate: false })
      if (done) toast.success(done)
    } catch (e) {
      toast.error("Değiştirilemedi", { description: e instanceof Error ? e.message : undefined })
      await mutate(PATH)
    } finally {
      setBusy(false)
    }
  }

  const version = data?.version ?? null
  const updated = pcs.filter((pc) => pc.agentVersion === version).length
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            Ajan güncellemesi
            {data && version && (
              <Badge variant={data.released ? "default" : "secondary"}>{data.released ? "herkese" : "deneme"}</Badge>
            )}
          </DialogTitle>
        </DialogHeader>
        {error ? (
          <LoadError error={error} />
        ) : !data ? (
          <Spinner />
        ) : !version ? (
          <p className="text-muted-foreground text-sm">Sunucuda ajan yok.</p>
        ) : (
          <div className="grid gap-4 text-sm">
            <div className="flex justify-between">
              <span>Sürüm {version}</span>
              <span className="text-muted-foreground tabular-nums">
                {updated} / {plural(pcs.length, "bilgisayar")}
              </span>
            </div>
            <fieldset className="grid gap-2" disabled={busy}>
              <legend className="text-muted-foreground mb-2">Deneme bilgisayarları</legend>
              <div className="grid max-h-60 gap-2 overflow-y-auto rounded-md border p-3">
                {pcs.map((pc) => (
                  <label key={pc.name} className="flex items-center gap-2">
                    <Checkbox
                      checked={data.testPcs.includes(pc.name)}
                      disabled={busy}
                      onCheckedChange={(on) =>
                        change({ testPcs: on ? [...data.testPcs, pc.name] : data.testPcs.filter((n) => n !== pc.name) })
                      }
                    />
                    <span className="flex-1">{pc.name}</span>
                    <span className="text-muted-foreground tabular-nums">{pc.agentVersion ?? "—"}</span>
                  </label>
                ))}
              </div>
            </fieldset>
          </div>
        )}
        <DialogFooter>
          <DialogClose render={<Button variant="outline" />}>Kapat</DialogClose>
          {data && version && (
            <Button
              variant={data.released ? "destructive" : "default"}
              disabled={busy}
              onClick={() =>
                data.released
                  ? change({ release: null }, "Dağıtım durduruldu")
                  : change({ release: version }, `${version} tüm bilgisayarlara dağıtılıyor`)
              }
            >
              {data.released ? "Dağıtımı durdur" : "Tüm bilgisayarlara dağıt"}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
