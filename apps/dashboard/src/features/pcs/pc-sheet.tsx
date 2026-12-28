"use client"

import { useRef, useState } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { PlusIcon } from "lucide-react"

import { send, type AgentEvent, type InstalledApp, type Job, type Pc } from "@/lib/api"
import { ago, formatTime } from "@/lib/format"
import { eventLabel } from "@/lib/labels"
import { useMe } from "@/components/session"
import { SimpleSelect } from "@/components/simple-select"
import { LoadError, StatusDot, TableSkeleton } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Separator } from "@/components/ui/separator"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Confirm } from "@/features/accounts/shared"
import { FlagCard } from "@/features/flags/flags"
import { PcAdmins } from "@/features/pcs/admins"
import { Remote } from "@/features/pcs/remote"
import { PcWallpaper } from "@/features/wallpapers/choice"

const NO_ROOM = "__none"
const ROLES = { lab: "lab bilgisayarı", general: "genel bilgisayar", teacher: "öğretmen bilgisayarı" }

export function PcSheet({ pc, onClose }: { pc: Pc | null; onClose: () => void }) {
  const me = useMe()
  const title = useRef<HTMLHeadingElement>(null)
  return (
    <Sheet open={pc !== null} onOpenChange={(open) => !open && onClose()}>
      {/* Not on the first button, which may delete a student's record. */}
      <SheetContent className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-xl" initialFocus={title}>
        {pc && (
          <>
            <SheetHeader>
              <SheetTitle ref={title} tabIndex={-1} className="flex outline-none items-center gap-2">
                <StatusDot online={pc.online} /> {pc.name}
              </SheetTitle>
              <SheetDescription>
                {pc.online ? "Çevrimiçi" : `Son görülme ${ago(pc.lastSeen)}`} · {pc.room ?? "dersliksiz"} ·{" "}
                {ROLES[pc.role]} · ajan {pc.agentVersion ?? "—"}
              </SheetDescription>
            </SheetHeader>
            <ScrollArea className="min-h-0 flex-1">
              <div className="flex flex-col gap-5 px-4 pb-6">
                <Details pc={pc} />
                {pc.online && pc.role !== "teacher" && pc.users.map((user) => <FlagCard key={user} account={user} />)}
                {me.role === "admin" && <Placement pc={pc} />}
                {me.role === "admin" && <PcWallpaper pc={pc} />}
                {me.role === "admin" && <PcAdmins pc={pc} />}
                <Separator />
                <Tabs defaultValue="apps">
                  <TabsList>
                    <TabsTrigger value="apps">Yüklü uygulamalar</TabsTrigger>
                    {me.role === "admin" && <TabsTrigger value="events">Olaylar</TabsTrigger>}
                    {me.remote && <TabsTrigger value="remote">Uzaktan</TabsTrigger>}
                  </TabsList>
                  <TabsContent value="apps" className="pt-3">
                    <Installed pc={pc} />
                  </TabsContent>
                  {me.remote && (
                    <TabsContent value="remote" className="pt-3">
                      <Remote pc={pc} />
                    </TabsContent>
                  )}
                  {me.role === "admin" && (
                    <TabsContent value="events" className="pt-3">
                      <Events pc={pc.name} />
                    </TabsContent>
                  )}
                </Tabs>
              </div>
            </ScrollArea>
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}

function Details({ pc }: { pc: Pc }) {
  const rows: [string, string][] = [
    ["Oturum", pc.online && pc.users.length ? pc.users.join(", ") : "kimse"],
    [
      "Wi-Fi",
      pc.wifi.map((w) => (!w.hardwareRadioOn ? "anahtar kapalı" : !w.radioOn ? "kapalı" : w.connected ? w.ssid ?? "bağlı" : "bağlı değil")).join(", ") ||
        "—",
    ],
    ["Wi-Fi kilidi", pc.wifiLocked ? "açık: yalnızca okul ağı" : "kapalı"],
    ...(pc.role !== "lab"
      ? ([["Giriş", !pc.signInLimited ? "henüz sınırlanmadı" : pc.role === "general" ? "personel ve izinli öğrenciler" : "yalnızca personel"]] as [string, string][])
      : []),
    ["Çevrimdışı açma", pc.offlineMode ? "derslik koduyla açık" : "kapalı"],
    ["Adres", pc.address ?? "—"],
  ]
  if (pc.maintenanceUntil) rows.push(["Bakım", `${formatTime(pc.maintenanceUntil)} kadar`])
  return (
    <dl className="grid grid-cols-[8rem_1fr] gap-x-4 gap-y-2 pt-2 text-sm">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted-foreground">{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  )
}

function Placement({ pc }: { pc: Pc }) {
  const me = useMe()
  const { mutate } = useSWRConfig()
  const [busy, setBusy] = useState(false)
  const [toLab, setToLab] = useState(false)

  async function update(change: { room?: string | null; role?: string }, done: string) {
    setBusy(true)
    try {
      await send("PATCH", `/pcs/${encodeURIComponent(pc.name)}`, change)
      await mutate("/pcs")
      toast.success(done)
    } catch (e) {
      toast.error("Değiştirilemedi", { description: e instanceof Error ? e.message : undefined })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <label className="grid min-w-0 gap-1.5 text-sm">
        <span className="text-muted-foreground">Derslik</span>
        <SimpleSelect
          value={pc.room ?? NO_ROOM}
          disabled={busy}
          label="Derslik"
          onChange={(room) => update({ room: room === NO_ROOM ? null : room }, `${pc.name} taşındı`)}
          options={[...me.rooms.map((r) => ({ value: r, label: r })), { value: NO_ROOM, label: "Dersliksiz" }]}
        />
      </label>
      <label className="grid min-w-0 gap-1.5 text-sm">
        <span className="text-muted-foreground">Görev</span>
        <SimpleSelect
          value={pc.role}
          disabled={busy}
          label="Görev"
          onChange={(role) => {
            if (role === pc.role) return
            if (role === "lab") setToLab(true)
            else void update({ role }, `${pc.name} artık ${ROLES[role as Pc["role"]]}`)
          }}
          options={[
            { value: "lab", label: "Lab bilgisayarı" },
            { value: "general", label: "Genel bilgisayar" },
            { value: "teacher", label: "Öğretmen bilgisayarı" },
          ]}
        />
      </label>
      <Confirm
        open={toLab}
        onOpenChange={setToLab}
        title={`${pc.name} lab bilgisayarı olsun mu?`}
        description="Bilgisayardaki kullanıcı profilleri silinir. H: sürücüsündekiler kalır."
        action="Lab bilgisayarı yap"
        destructive
        onConfirm={() => update({ role: "lab" }, `${pc.name} artık lab bilgisayarı`)}
      />
    </div>
  )
}

function Installed({ pc }: { pc: Pc }) {
  const me = useMe()
  const { mutate } = useSWRConfig()
  const { data, error, isLoading } = useSWR<{ apps: InstalledApp[] }>(`/pcs/${encodeURIComponent(pc.name)}/apps`)

  async function add(app: InstalledApp) {
    try {
      const job = await send<Job>("POST", "/apps", { pc: pc.name, key: app.key })
      await mutate("/apps")
      toast.info(job.label, { description: "Kurulum dosyası indiriliyor." })
    } catch (e) {
      toast.error("Uygulama eklenemedi", { description: e instanceof Error ? e.message : undefined })
    }
  }

  if (error) return <LoadError error={error} />
  if (isLoading || !data) return <TableSkeleton rows={4} />
  if (data.apps.length === 0)
    return <p className="text-muted-foreground text-sm">Henüz bildirilmedi.</p>
  return (
    <ul className="divide-y text-sm">
      {data.apps.map((app) => {
        const match = app.packages.length === 1 ? app.packages[0] : null
        return (
          <li key={app.key} className="flex items-center gap-3 py-2">
            <div className="min-w-0 flex-1">
              <div className="truncate font-medium">{app.name}</div>
              <div className="text-muted-foreground truncate text-xs">
                {[app.version, app.publisher].filter(Boolean).join(" · ") || "—"}
                {match && match.latest !== app.version && ` · son sürüm ${match.latest}`}
              </div>
            </div>
            {app.packages.some((p) => p.inCatalog) ? (
              <Badge variant="secondary">katalogda</Badge>
            ) : match ? (
              me.role === "admin" ? (
                <Button size="sm" variant="outline" onClick={() => add(app)}>
                  <PlusIcon /> Tüm bilgisayarlara ekle
                </Button>
              ) : (
                <Badge variant="outline">winget&apos;te var</Badge>
              )
            ) : app.packages.length > 1 ? (
              <Badge variant="outline">{app.packages.length} winget eşleşmesi</Badge>
            ) : null}
          </li>
        )
      })}
    </ul>
  )
}

function Events({ pc }: { pc: string }) {
  const { data, error, isLoading } = useSWR<{ events: AgentEvent[] }>(`/pcs/${encodeURIComponent(pc)}/events`)
  if (error) return <LoadError error={error} />
  if (isLoading || !data) return <TableSkeleton rows={4} />
  if (data.events.length === 0) return <p className="text-muted-foreground text-sm">Olay yok.</p>
  return (
    <ul className="divide-y text-sm">
      {data.events.map((e) => (
        <li key={e.id} className="grid grid-cols-[7.5rem_1fr] gap-3 py-2">
          <span className="text-muted-foreground tabular-nums">{formatTime(e.at)}</span>
          <div className="min-w-0">
            <div className="font-medium">{eventLabel(e.kind)}</div>
            <div className="text-muted-foreground text-xs break-words">
              {Object.entries(e.data)
                .filter(([, v]) => v !== null && v !== "")
                .map(([k, v]) => `${k}=${typeof v === "string" ? v : JSON.stringify(v)}`)
                .join("  ")}
            </div>
          </div>
        </li>
      ))}
    </ul>
  )
}

