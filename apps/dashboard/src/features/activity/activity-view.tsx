"use client"

import { useEffect, useState } from "react"
import useSWR from "swr"
import { EyeIcon, RefreshCwIcon } from "lucide-react"

import type { ActivityEntry, ActivityPage, ActivityPart, Flag, Lookup, Pc } from "@/lib/api"
import { formatClock, formatTime, isToday, plural } from "@/lib/format"
import { useMe } from "@/components/session"
import { SimpleSelect } from "@/components/simple-select"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty"
import { Input } from "@/components/ui/input"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { FlagActivity, FlagMark, useFlags } from "@/features/flags/flags"
import { ActivitySwitch, PARTS } from "./activity-switch"
import { WHAT } from "./what"

const ANY = "__any"
const RANGES = [
  { value: "1", label: "Son bir saat" },
  { value: "today", label: "Bugün" },
  { value: "168", label: "Son 7 gün" },
  { value: "all", label: "Tümü" },
]

export function ActivityView() {
  const me = useMe()
  const admin = me.role === "admin"
  const [tab, setTab] = useState("log")
  const page = <ActivityLog onSwitch={admin ? () => setTab("switch") : undefined} />
  return (
    <>
      <PageHeader
        title="Etkinlik"
        description="Kayda her bakış adınızla kaydedilir."
      />
      {admin ? (
        <Tabs value={tab} onValueChange={(value) => setTab(String(value))}>
          <TabsList>
            <TabsTrigger value="log">Kayıt</TabsTrigger>
            <TabsTrigger value="switch">Aç / kapat</TabsTrigger>
            <TabsTrigger value="lookups">Kim baktı</TabsTrigger>
          </TabsList>
          <TabsContent value="log" className="flex flex-col gap-4 pt-2">
            {page}
          </TabsContent>
          <TabsContent value="switch" className="max-w-2xl pt-2">
            <ActivitySwitch state={me.activity} />
          </TabsContent>
          <TabsContent value="lookups" className="pt-2">
            <Lookups />
          </TabsContent>
        </Tabs>
      ) : (
        page
      )}
    </>
  )
}

/** The log and its filters. onSwitch, for admins, opens the on/off switches. */
function ActivityLog({ onSwitch }: { onSwitch?: () => void }) {
  const me = useMe()
  const admin = me.role === "admin"
  const recording = PARTS.filter((p) => me.activity.on.includes(p.part)).map((p) => p.title.toLocaleLowerCase("tr"))
  const { data: pcs } = useSWR<{ pcs: Pc[] }>("/pcs")
  const flags = useFlags()
  const [userText, setUserText] = useState("")
  const [user, setUser] = useState("")
  const [pc, setPc] = useState(ANY)
  const [part, setPart] = useState<ActivityPart | typeof ANY>(ANY)
  const [range, setRange] = useState("today")
  // The window starts when the range is picked: a re-render mustn't move it and record another look.
  const [anchor, setAnchor] = useState(() => Date.now())

  useEffect(() => {
    const timer = setTimeout(() => setUser(userText.trim()), 400)
    return () => clearTimeout(timer)
  }, [userText])

  const params = new URLSearchParams()
  if (user) params.set("user", user)
  if (pc !== ANY) params.set("pc", pc)
  if (part !== ANY) params.set("kind", part)
  const since = sinceOf(range, anchor)
  if (since) params.set("since", since)
  // Each read is recorded as a look at the log: no refreshing on a timer or on focus.
  const { data, error, isLoading, isValidating, mutate } = useSWR<ActivityPage>(`/activity?${params}`, {
    refreshInterval: 0,
    revalidateOnFocus: false,
    revalidateOnReconnect: false,
  })

  if (recording.length === 0 && data && data.entries.length === 0)
    return (
      <Empty className="border">
        <EmptyHeader>
          <EmptyMedia variant="icon">
            <EyeIcon />
          </EmptyMedia>
          <EmptyTitle>Etkinlik kaydı kapalı</EmptyTitle>
          <EmptyDescription>Lab bilgisayarlarında hiçbir şey kaydedilmiyor.</EmptyDescription>
        </EmptyHeader>
        {onSwitch && (
          <EmptyContent>
            <Button variant="outline" onClick={onSwitch}>
              Kaydı aç
            </Button>
          </EmptyContent>
        )}
      </Empty>
    )

  return (
    <>
      <Alert className="flex flex-wrap items-center justify-between gap-2">
        <AlertDescription className="flex items-center gap-2">
          <span className={`size-2 shrink-0 rounded-full ${recording.length ? "bg-red-500" : "bg-muted-foreground/40"}`} />
          {recording.length ? `Kaydediliyor: ${recording.join(", ")}` : "Kayıt kapalı"}
        </AlertDescription>
        {onSwitch && (
          <Button size="sm" variant="outline" onClick={onSwitch}>
            Aç / kapat
          </Button>
        )}
      </Alert>
      <div className="flex flex-wrap items-center gap-2">
        <Input
          placeholder="Öğrenci kullanıcı adı"
          value={userText}
          onChange={(e) => setUserText(e.target.value)}
          className="w-48"
          aria-label="Öğrenci kullanıcı adı"
        />
        <SimpleSelect
          value={pc}
          onChange={setPc}
          label="Bilgisayar"
          className="w-44"
          options={[{ value: ANY, label: "Tüm bilgisayarlar" }, ...(pcs?.pcs ?? []).filter((p) => p.role !== "teacher").map((p) => ({ value: p.name, label: p.name }))]}
        />
        <SimpleSelect
          value={part}
          onChange={(value) => setPart(value as ActivityPart | typeof ANY)}
          label="Tür"
          className="w-36"
          options={[{ value: ANY, label: "Tümü" }, ...PARTS.map((p) => ({ value: p.part, label: p.title }))]}
        />
        {admin && (
          <SimpleSelect
            value={range}
            onChange={(value) => {
              setRange(value)
              setAnchor(Date.now())
            }}
            options={RANGES}
            label="Zaman"
            className="w-40"
          />
        )}
        <Button variant="outline" onClick={() => mutate()} disabled={isValidating}>
          <RefreshCwIcon className={isValidating ? "animate-spin" : undefined} /> Yenile
        </Button>
        {data && (
          <span className="text-muted-foreground ml-auto text-sm">
            {plural(data.entries.length, "kayıt")}
            {data.limited && " · dersliklerim, bugün"}
          </span>
        )}
      </div>
      {error ? (
        <LoadError error={error} />
      ) : isLoading || !data ? (
        <TableSkeleton />
      ) : (
        <div className="rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-0" />
                <TableHead className="w-28">Saat</TableHead>
                <TableHead>Bilgisayar</TableHead>
                <TableHead>Öğrenci</TableHead>
                <TableHead>Ne</TableHead>
                <TableHead>Ayrıntı</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.entries.length === 0 && (
                <TableRow>
                  <TableCell colSpan={6} className="text-muted-foreground h-24 text-center">
                    Kayıt yok.
                  </TableCell>
                </TableRow>
              )}
              {[...data.entries].reverse().map((entry) => (
                <Row key={entry.id} entry={entry} flagsOf={flags.of} />
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </>
  )
}

function Row({ entry, flagsOf }: { entry: ActivityEntry; flagsOf: (account: string) => Flag[] }) {
  const what = WHAT[entry.kind]
  const student = entry.user.split("\\").pop() ?? ""
  const flagged = flagsOf(student)
  return (
    <TableRow>
      <TableCell className="pr-0">
        <FlagActivity account={student} entry={entry} flagged={flagged} />
      </TableCell>
      <TableCell className="text-muted-foreground tabular-nums">{isToday(entry.at) ? formatClock(entry.at) : formatTime(entry.at)}</TableCell>
      <TableCell>{entry.pc}</TableCell>
      <TableCell className="font-medium">
        <span className="flex items-center gap-2">
          {student} <FlagMark entries={flagged} />
        </span>
      </TableCell>
      <TableCell>
        <span className="flex items-center gap-2">
          <what.icon className="text-muted-foreground size-4" />
          <span className="text-muted-foreground">{what.verb}</span>
          {entry.kind !== "sign-in" && entry.kind !== "sign-out" && <span className="font-medium">{entry.name}</span>}
        </span>
      </TableCell>
      <TableCell className="text-muted-foreground max-w-xs truncate" title={entry.detail ?? undefined}>
        {entry.kind === "web" ? (entry.detail ? `${entry.detail} ile` : "") : entry.kind.startsWith("app") ? entry.detail : ""}
      </TableCell>
    </TableRow>
  )
}

function Lookups() {
  const { data, error, isLoading } = useSWR<{ lookups: Lookup[] }>("/activity/lookups")
  if (error) return <LoadError error={error} />
  if (isLoading || !data) return <TableSkeleton />
  return (
    <div className="rounded-lg border">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead className="w-36">Zaman</TableHead>
            <TableHead>Kim</TableHead>
            <TableHead>Arama</TableHead>
            <TableHead className="text-right">Kayıt</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {data.lookups.length === 0 && (
            <TableRow>
              <TableCell colSpan={4} className="text-muted-foreground h-24 text-center">
                Henüz kimse bakmadı.
              </TableCell>
            </TableRow>
          )}
          {data.lookups.map((x, i) => (
            <TableRow key={i}>
              <TableCell className="text-muted-foreground tabular-nums">{formatTime(x.at)}</TableCell>
              <TableCell className="font-medium">{x.by}</TableCell>
              <TableCell className="text-muted-foreground font-mono text-xs">{x.query || "tümü"}</TableCell>
              <TableCell className="text-right tabular-nums">{x.rows}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

function sinceOf(range: string, anchor: number): string | null {
  if (range === "all") return null
  const t = new Date(anchor)
  if (range === "today") t.setHours(0, 0, 0, 0)
  else t.setHours(t.getHours() - Number(range))
  t.setSeconds(0, 0)
  return t.toISOString()
}
