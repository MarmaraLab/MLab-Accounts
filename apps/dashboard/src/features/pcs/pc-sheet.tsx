"use client"

import { useState } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { PlusIcon } from "lucide-react"

import { send, type AgentEvent, type InstalledApp, type Job, type Pc } from "@/lib/api"
import { ago, formatTime } from "@/lib/format"
import { useMe } from "@/components/session"
import { SimpleSelect } from "@/components/simple-select"
import { LoadError, StatusDot, TableSkeleton } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Separator } from "@/components/ui/separator"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"

const NO_ROOM = "__none"

export function PcSheet({ pc, onClose }: { pc: Pc | null; onClose: () => void }) {
  const me = useMe()
  return (
    <Sheet open={pc !== null} onOpenChange={(open) => !open && onClose()}>
      <SheetContent className="w-full gap-0 sm:max-w-xl">
        {pc && (
          <>
            <SheetHeader>
              <SheetTitle className="flex items-center gap-2">
                <StatusDot online={pc.online} /> {pc.name}
              </SheetTitle>
              <SheetDescription>
                {pc.online ? "Online" : `Last seen ${ago(pc.lastSeen)}`} · {pc.room ?? "no room"} ·{" "}
                {pc.role === "teacher" ? "teacher PC" : "lab PC"} · agent {pc.agentVersion ?? "—"}
              </SheetDescription>
            </SheetHeader>
            <ScrollArea className="min-h-0 flex-1">
              <div className="flex flex-col gap-5 px-4 pb-6">
                <Details pc={pc} />
                {me.role === "admin" && <Placement pc={pc} />}
                <Separator />
                <Tabs defaultValue="apps">
                  <TabsList>
                    <TabsTrigger value="apps">Installed apps</TabsTrigger>
                    {me.role === "admin" && <TabsTrigger value="events">Events</TabsTrigger>}
                  </TabsList>
                  <TabsContent value="apps" className="pt-3">
                    <Installed pc={pc} />
                  </TabsContent>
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
    ["Signed in", pc.online && pc.users.length ? pc.users.join(", ") : "nobody"],
    [
      "Wi-Fi",
      pc.wifi.map((w) => (!w.hardwareRadioOn ? "radio switched off" : !w.radioOn ? "radio off" : w.connected ? w.ssid ?? "connected" : "disconnected")).join(", ") ||
        "—",
    ],
    ["Wi-Fi lock", pc.wifiLocked ? "on: only the school network" : "off"],
    ["Offline unlock", pc.offlineMode ? "open with the room's code" : "off"],
    ["Address", pc.address ?? "—"],
  ]
  if (pc.maintenanceUntil) rows.push(["Maintenance", `until ${formatTime(pc.maintenanceUntil)}`])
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

  async function update(change: { room?: string | null; role?: string }, done: string) {
    setBusy(true)
    try {
      await send("PATCH", `/pcs/${encodeURIComponent(pc.name)}`, change)
      await mutate("/pcs")
      toast.success(done, { description: "The PC picks it up at its next check-in." })
    } catch (e) {
      toast.error("Couldn't change the PC", { description: e instanceof Error ? e.message : undefined })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <label className="grid gap-1.5 text-sm">
        <span className="text-muted-foreground">Room</span>
        <SimpleSelect
          value={pc.room ?? NO_ROOM}
          disabled={busy}
          label="Room"
          onChange={(room) => update({ room: room === NO_ROOM ? null : room }, `${pc.name} moved`)}
          options={[...me.rooms.map((r) => ({ value: r, label: r })), { value: NO_ROOM, label: "No room" }]}
        />
      </label>
      <label className="grid gap-1.5 text-sm">
        <span className="text-muted-foreground">Role</span>
        <SimpleSelect
          value={pc.role}
          disabled={busy}
          label="Role"
          onChange={(role) => update({ role }, role === "teacher" ? `${pc.name} is a teacher PC` : `${pc.name} is a lab PC`)}
          options={[
            { value: "lab", label: "Lab PC" },
            { value: "teacher", label: "Teacher PC (Veyon Master)" },
          ]}
        />
      </label>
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
      toast.info(job.label, { description: "Downloading the installer. Follow it on the Apps page." })
    } catch (e) {
      toast.error("Couldn't add the app", { description: e instanceof Error ? e.message : undefined })
    }
  }

  if (error) return <LoadError error={error} />
  if (isLoading || !data) return <TableSkeleton rows={4} />
  if (data.apps.length === 0)
    return <p className="text-muted-foreground text-sm">This PC hasn&apos;t reported its programs yet.</p>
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
                {match && match.latest !== app.version && ` · latest ${match.latest}`}
              </div>
            </div>
            {app.packages.some((p) => p.inCatalog) ? (
              <Badge variant="secondary">in catalog</Badge>
            ) : match ? (
              me.role === "admin" ? (
                <Button size="sm" variant="outline" onClick={() => add(app)}>
                  <PlusIcon /> Add to all PCs
                </Button>
              ) : (
                <Badge variant="outline">in winget</Badge>
              )
            ) : app.packages.length > 1 ? (
              <Badge variant="outline">{app.packages.length} winget matches</Badge>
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
  if (data.events.length === 0) return <p className="text-muted-foreground text-sm">No events.</p>
  return (
    <ul className="divide-y text-sm">
      {data.events.map((e) => (
        <li key={e.id} className="grid grid-cols-[7.5rem_1fr] gap-3 py-2">
          <span className="text-muted-foreground tabular-nums">{formatTime(e.at)}</span>
          <div className="min-w-0">
            <div className="font-medium">{e.kind}</div>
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

