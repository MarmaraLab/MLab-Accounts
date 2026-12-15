"use client"

import { useMemo, useState } from "react"
import useSWR from "swr"
import { LockIcon, SearchIcon, WifiIcon, WifiOffIcon } from "lucide-react"

import type { Pc } from "@/lib/api"
import { ago, plural } from "@/lib/format"
import { useMe } from "@/components/session"
import { SimpleSelect } from "@/components/simple-select"
import { LoadError, PageHeader, StatusDot, TableSkeleton } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { PcSheet } from "./pc-sheet"

const ALL = "__all"
const NO_ROOM = "__none"

export function PcsView() {
  const me = useMe()
  const { data, error, isLoading } = useSWR<{ pcs: Pc[] }>("/pcs", { refreshInterval: 10_000 })
  const [room, setRoom] = useState(ALL)
  const [query, setQuery] = useState("")
  const [selected, setSelected] = useState<string | null>(null)

  const pcs = useMemo(() => {
    const q = query.trim().toLocaleLowerCase("tr")
    return (data?.pcs ?? []).filter(
      (pc) =>
        (room === ALL || (room === NO_ROOM ? pc.room === null : pc.room === room)) &&
        (!q || pc.name.toLocaleLowerCase("tr").includes(q) || pc.users.some((u) => u.toLocaleLowerCase("tr").includes(q))),
    )
  }, [data, room, query])

  const all = data?.pcs ?? []
  const online = all.filter((pc) => pc.online).length
  const signedIn = all.reduce((n, pc) => n + (pc.online ? pc.users.length : 0), 0)
  const offlineMode = all.filter((pc) => pc.online && pc.offlineMode).length
  const roomOptions = [
    { value: ALL, label: "All rooms" },
    ...me.rooms.map((r) => ({ value: r, label: r })),
    ...(me.role === "admin" ? [{ value: NO_ROOM, label: "No room" }] : []),
  ]
  const current = all.find((pc) => pc.name === selected) ?? null

  return (
    <>
      <PageHeader
        title="PCs"
        description={
          me.role === "admin"
            ? "Every PC the agent runs on. Click one for its details."
            : `The PCs in your ${me.rooms.length === 1 ? "room" : "rooms"}: ${me.rooms.join(", ") || "none yet, ask an admin"}.`
        }
      />
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Stat title="Online" value={`${online} / ${all.length}`} hint="checked in within the last two minutes" />
        <Stat title="Signed in" value={String(signedIn)} hint="users on PCs that are online" />
        <Stat title="Offline unlock" value={String(offlineMode)} hint="PCs open with the room's code" />
        <Stat
          title="Agent versions"
          value={String(new Set(all.map((pc) => pc.agentVersion).filter(Boolean)).size)}
          hint={[...new Set(all.map((pc) => pc.agentVersion).filter(Boolean))].join(", ") || "—"}
        />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative w-full max-w-xs">
          <SearchIcon className="text-muted-foreground absolute top-1/2 left-2.5 size-4 -translate-y-1/2" />
          <Input
            placeholder="PC or user"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="pl-8"
            aria-label="Search PCs or users"
          />
        </div>
        <SimpleSelect value={room} onChange={setRoom} options={roomOptions} className="w-40" label="Room" />
        <span className="text-muted-foreground ml-auto text-sm">{plural(pcs.length, "PC")}</span>
      </div>
      {error ? (
        <LoadError error={error} />
      ) : isLoading ? (
        <TableSkeleton />
      ) : (
        <div className="rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>PC</TableHead>
                <TableHead>Room</TableHead>
                <TableHead>Signed in</TableHead>
                <TableHead>Wi-Fi</TableHead>
                <TableHead>Agent</TableHead>
                <TableHead className="text-right">Last seen</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {pcs.length === 0 && (
                <TableRow>
                  <TableCell colSpan={6} className="text-muted-foreground h-24 text-center">
                    No PCs here. A PC appears after its first check-in.
                  </TableCell>
                </TableRow>
              )}
              {pcs.map((pc) => (
                <TableRow key={pc.name} className="cursor-pointer" onClick={() => setSelected(pc.name)}>
                  <TableCell>
                    <div className="flex items-center gap-2 font-medium">
                      <StatusDot online={pc.online} />
                      {pc.name}
                      {pc.role === "teacher" && <Badge variant="secondary">teacher</Badge>}
                      {pc.online && pc.offlineMode && <Badge variant="outline">offline unlock</Badge>}
                    </div>
                  </TableCell>
                  <TableCell className="text-muted-foreground">{pc.room ?? "—"}</TableCell>
                  <TableCell>{pc.online && pc.users.length ? pc.users.join(", ") : <span className="text-muted-foreground">—</span>}</TableCell>
                  <TableCell>
                    <WifiCell pc={pc} />
                  </TableCell>
                  <TableCell className="text-muted-foreground tabular-nums">{pc.agentVersion ?? "—"}</TableCell>
                  <TableCell className="text-muted-foreground text-right">{pc.online ? "now" : ago(pc.lastSeen)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      <PcSheet pc={current} onClose={() => setSelected(null)} />
    </>
  )
}

function Stat({ title, value, hint }: { title: string; value: string; hint: string }) {
  return (
    <Card size="sm">
      <CardHeader>
        <CardDescription>{title}</CardDescription>
        <CardTitle className="text-2xl tabular-nums">{value}</CardTitle>
        <CardDescription className="truncate text-xs">{hint}</CardDescription>
      </CardHeader>
    </Card>
  )
}

function WifiCell({ pc }: { pc: Pc }) {
  if (!pc.online || pc.wifi.length === 0) return <span className="text-muted-foreground">—</span>
  const w = pc.wifi[0]
  const off = !w.hardwareRadioOn || !w.radioOn
  return (
    <span className="flex items-center gap-1.5">
      {off || !w.connected ? <WifiOffIcon className="text-destructive size-4" /> : <WifiIcon className="size-4" />}
      {!w.hardwareRadioOn ? "radio switched off" : !w.radioOn ? "radio off" : w.connected ? w.ssid : "disconnected"}
      {pc.wifiLocked && <LockIcon className="text-muted-foreground size-3" aria-label="locked to the school network" />}
    </span>
  )
}
