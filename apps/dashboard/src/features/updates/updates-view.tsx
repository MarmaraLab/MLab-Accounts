"use client"

import { useState } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { TriangleAlertIcon } from "lucide-react"

import { send, type UpdateMode, type WindowsUpdate, type WindowsUpdates } from "@/lib/api"
import { plural } from "@/lib/format"
import { useMe } from "@/components/session"
import { SimpleSelect } from "@/components/simple-select"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Alert, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"

const PATH = "/updates"
/** Security fixes held back this long are worth a warning. */
const LATE_DAYS = 45

/** Windows updates and who gets them (ADR 0018), for admins. */
export function UpdatesView() {
  const admin = useMe().role === "admin"
  const { mutate } = useSWRConfig()
  const { data, error, isLoading } = useSWR<WindowsUpdates>(admin ? PATH : null, { refreshInterval: 30_000 })
  const [busy, setBusy] = useState(false)

  async function change(path: string, body: object, done: string) {
    setBusy(true)
    try {
      await mutate(PATH, await send<WindowsUpdates>("PUT", path, body), { revalidate: false })
      toast.success(done)
    } catch (e) {
      toast.error("Değiştirilemedi", { description: e instanceof Error ? e.message : undefined })
      await mutate(PATH)
    } finally {
      setBusy(false)
    }
  }
  const decide = (u: WindowsUpdate, state: WindowsUpdate["state"], done: string) =>
    change(`${PATH}/${u.id}`, { state }, `${u.kb ?? "Güncelleme"} ${done}`)

  if (!admin) return <PageHeader title="Güncellemeler" />
  const behind = (data?.pcs ?? []).filter((pc) => (pc.behindDays ?? 0) >= 60)
  return (
    <>
      <PageHeader title="Güncellemeler">
        {data && (
          <SimpleSelect
            value={data.mode}
            disabled={busy}
            label="Windows güncellemeleri"
            className="w-56"
            onChange={(mode) => change(PATH, { mode }, "Ayar değişti")}
            options={[
              { value: "auto" satisfies UpdateMode, label: "Üç hafta sonra otomatik" },
              { value: "approve" satisfies UpdateMode, label: "Onay bekle" },
            ]}
          />
        )}
      </PageHeader>
      {data && data.testPcs.length === 0 && <Warning>Deneme bilgisayarı seçilmedi</Warning>}
      {data?.oldestWaiting != null && data.oldestWaiting >= LATE_DAYS && (
        <Warning>Bir güvenlik güncellemesi {data.oldestWaiting} gündür bekliyor</Warning>
      )}
      {behind.length > 0 && (
        <Warning>60 gündür güncellenmeyen: {behind.map((pc) => pc.name).join(", ")}</Warning>
      )}
      {error ? (
        <LoadError error={error} />
      ) : isLoading || !data ? (
        <TableSkeleton />
      ) : (
        <div className="rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Güncelleme</TableHead>
                <TableHead>Eksik</TableHead>
                <TableHead>Durum</TableHead>
                <TableHead className="w-0" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.updates.length === 0 && (
                <TableRow>
                  <TableCell colSpan={4} className="text-muted-foreground h-24 text-center">
                    Bekleyen güncelleme yok.
                  </TableCell>
                </TableRow>
              )}
              {data.updates.map((u) => (
                <TableRow key={u.id}>
                  <TableCell className="whitespace-normal">
                    <div className="flex flex-wrap items-center gap-2 font-medium">
                      {u.title}
                      {u.security && <Badge variant="outline">güvenlik</Badge>}
                    </div>
                  </TableCell>
                  <TableCell className="text-muted-foreground tabular-nums" title={u.missing.join(", ")}>
                    {u.missing.length ? plural(u.missing.length, "bilgisayar") : "—"}
                  </TableCell>
                  <TableCell className="whitespace-normal">
                    <Status u={u} />
                  </TableCell>
                  <TableCell>
                    <div className="flex justify-end gap-2">
                      {u.state !== null && (
                        <Button size="sm" variant="ghost" disabled={busy} onClick={() => decide(u, null, "ayara bırakıldı")}>
                          Geri al
                        </Button>
                      )}
                      {u.state !== "held" && (
                        <Button size="sm" variant="outline" disabled={busy} onClick={() => decide(u, "held", "durduruldu")}>
                          Durdur
                        </Button>
                      )}
                      {!u.everyone && (
                        <Button size="sm" disabled={busy} onClick={() => decide(u, "released", "dağıtılıyor")}>
                          Dağıt
                        </Button>
                      )}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </>
  )
}

function Status({ u }: { u: WindowsUpdate }) {
  if (u.state === "held")
    return (
      <div className="grid gap-1">
        <Badge variant="destructive">durduruldu</Badge>
        {u.reason && <span className="text-muted-foreground text-xs">{u.reason}</span>}
      </div>
    )
  if (u.everyone) return <Badge>herkese</Badge>
  return (
    <div className="flex items-center gap-2">
      <Badge variant="secondary">deneme</Badge>
      <span className="text-muted-foreground text-xs">
        {u.daysLeft !== null ? `${u.daysLeft} gün sonra herkese` : `${u.days} gündür onay bekliyor`}
      </span>
    </div>
  )
}

function Warning({ children }: { children: React.ReactNode }) {
  return (
    <Alert>
      <TriangleAlertIcon />
      <AlertTitle>{children}</AlertTitle>
    </Alert>
  )
}
