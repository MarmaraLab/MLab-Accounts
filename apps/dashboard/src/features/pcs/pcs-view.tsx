"use client"

import { useMemo, useState } from "react"
import useSWR from "swr"
import { CircleArrowUpIcon, KeyRoundIcon, LockIcon, SearchIcon, WifiIcon, WifiOffIcon } from "lucide-react"

import type { Pc } from "@/lib/api"
import { ago, fold, plural } from "@/lib/format"
import { cn } from "@/lib/utils"
import { useMe } from "@/components/session"
import { SimpleSelect } from "@/components/simple-select"
import { LoadError, PageHeader, StatusDot, TableSkeleton } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { FlagMark, flaggedFirst, useFlags } from "@/features/flags/flags"
import { OfflineCodeDialog } from "@/features/rooms/offline-code"
import { AgentUpdateDialog } from "./agent-update"
import { PcSheet } from "./pc-sheet"

const ALL = "__all"
const NO_ROOM = "__none"

export function PcsView() {
  const me = useMe()
  const { data, error, isLoading } = useSWR<{ pcs: Pc[] }>("/pcs", { refreshInterval: 10_000 })
  const flags = useFlags()
  const [room, setRoom] = useState(ALL)
  const [query, setQuery] = useState("")
  const [selected, setSelected] = useState<string | null>(null)
  const [codeOpen, setCodeOpen] = useState(false)
  const [updateOpen, setUpdateOpen] = useState(false)

  const pcs = useMemo(() => {
    const q = fold(query.trim())
    const found = (data?.pcs ?? []).filter(
      (pc) =>
        (room === ALL || (room === NO_ROOM ? pc.room === null : pc.room === room)) &&
        (!q || fold(pc.name).includes(q) || pc.users.some((u) => fold(u).includes(q))),
    )
    return flaggedFirst(found, flags.on)
  }, [data, room, query, flags])

  const all = data?.pcs ?? []
  const online = all.filter((pc) => pc.online).length
  const signedIn = all.reduce((n, pc) => n + (pc.online ? pc.users.length : 0), 0)
  const offlineMode = all.filter((pc) => pc.online && pc.offlineMode).length
  const roomOptions = [
    { value: ALL, label: "Tüm derslikler" },
    ...me.rooms.map((r) => ({ value: r, label: r })),
    ...(me.role === "admin" ? [{ value: NO_ROOM, label: "Dersliksiz" }] : []),
  ]
  const current = all.find((pc) => pc.name === selected) ?? null

  return (
    <>
      <PageHeader
        title="Bilgisayarlar"
        description={
          me.role === "admin" ? undefined : `Dersliklerim: ${me.rooms.join(", ") || "henüz yok, yöneticiye başvurun"}`
        }
      >
        {me.role === "admin" && (
          <Button variant="outline" onClick={() => setUpdateOpen(true)}>
            <CircleArrowUpIcon /> Ajan güncellemesi
          </Button>
        )}
        {me.rooms.length > 0 && (
          <Button variant="outline" onClick={() => setCodeOpen(true)}>
            <KeyRoundIcon /> Derslik kodu
          </Button>
        )}
      </PageHeader>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Stat title="Çevrimiçi" value={`${online} / ${all.length}`} hint="son iki dakikada bağlanan" />
        <Stat title="Oturum açık" value={String(signedIn)} hint="çevrimiçi bilgisayarlarda" />
        <Stat title="Çevrimdışı açma" value={String(offlineMode)} hint="derslik koduyla açık" />
        <Stat
          title="Ajan sürümleri"
          value={String(new Set(all.map((pc) => pc.agentVersion).filter(Boolean)).size)}
          hint={[...new Set(all.map((pc) => pc.agentVersion).filter(Boolean))].join(", ") || "—"}
        />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative w-full max-w-xs">
          <SearchIcon className="text-muted-foreground absolute top-1/2 left-2.5 size-4 -translate-y-1/2" />
          <Input
            placeholder="Bilgisayar veya kullanıcı"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="pl-8"
            aria-label="Bilgisayar veya kullanıcı ara"
          />
        </div>
        <SimpleSelect value={room} onChange={setRoom} options={roomOptions} className="w-44" label="Derslik" />
        <span className="text-muted-foreground ml-auto text-sm">{plural(pcs.length, "bilgisayar")}</span>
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
                <TableHead>Bilgisayar</TableHead>
                <TableHead>Derslik</TableHead>
                <TableHead>Oturum</TableHead>
                <TableHead>Wi-Fi</TableHead>
                <TableHead>Ajan</TableHead>
                <TableHead className="text-right">Son görülme</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {pcs.length === 0 && (
                <TableRow>
                  <TableCell colSpan={6} className="text-muted-foreground h-24 text-center">
                    Bilgisayar yok.
                  </TableCell>
                </TableRow>
              )}
              {pcs.map((pc) => (
                <TableRow key={pc.name} className={cn("cursor-pointer", flags.on(pc) && "bg-amber-500/10 hover:bg-amber-500/20")}
                  onClick={() => setSelected(pc.name)}
                >
                  <TableCell>
                    <div className="flex items-center gap-2 font-medium">
                      <StatusDot online={pc.online} />
                      {pc.name}
                      {pc.role === "teacher" && <Badge variant="secondary">öğretmen</Badge>}
                      {pc.role === "general" && <Badge variant="secondary">genel</Badge>}
                      {pc.online && pc.offlineMode && <Badge variant="outline">çevrimdışı açma</Badge>}
                    </div>
                  </TableCell>
                  <TableCell className="text-muted-foreground">{pc.room ?? "—"}</TableCell>
                  <TableCell>
                    {pc.online && pc.users.length ? (
                      <span className="flex items-center gap-2">
                        {pc.users.join(", ")} <FlagMark entries={pc.users.flatMap(flags.of)} />
                      </span>
                    ) : (
                      <span className="text-muted-foreground">—</span>
                    )}
                  </TableCell>
                  <TableCell>
                    <WifiCell pc={pc} />
                  </TableCell>
                  <TableCell className="text-muted-foreground tabular-nums">{pc.agentVersion ?? "—"}</TableCell>
                  <TableCell className="text-muted-foreground text-right">{pc.online ? "şimdi" : ago(pc.lastSeen)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      <PcSheet pc={current} onClose={() => setSelected(null)} />
      {updateOpen && <AgentUpdateDialog pcs={all} onClose={() => setUpdateOpen(false)} />}
      {codeOpen && (
        <OfflineCodeDialog
          rooms={me.rooms}
          room={me.rooms.includes(room) ? room : me.rooms[0]}
          onClose={() => setCodeOpen(false)}
        />
      )}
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
      {!w.hardwareRadioOn ? "anahtar kapalı" : !w.radioOn ? "kapalı" : w.connected ? w.ssid : "bağlı değil"}
      {pc.wifiLocked && <LockIcon className="text-muted-foreground size-3" aria-label="okul ağına kilitli" />}
    </span>
  )
}
