"use client"

import { useEffect, useState } from "react"
import useSWR from "swr"
import { AppWindowIcon, EyeIcon, GlobeIcon, LogInIcon, LogOutIcon, RefreshCwIcon, XIcon } from "lucide-react"

import type { ActivityEntry, ActivityKind, ActivityPage, ActivityPart, Lookup, Pc } from "@/lib/api"
import { formatClock, formatTime, isToday } from "@/lib/format"
import { useMe } from "@/components/session"
import { SimpleSelect } from "@/components/simple-select"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty"
import { Input } from "@/components/ui/input"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { ActivitySwitch, PARTS } from "./activity-switch"

const ANY = "__any"
const WHAT: Record<ActivityKind, { verb: string; icon: typeof GlobeIcon }> = {
  "sign-in": { verb: "signed in", icon: LogInIcon },
  "sign-out": { verb: "signed out", icon: LogOutIcon },
  "app-open": { verb: "opened", icon: AppWindowIcon },
  "app-close": { verb: "closed", icon: XIcon },
  web: { verb: "visited", icon: GlobeIcon },
}
const RANGES = [
  { value: "1", label: "Last hour" },
  { value: "today", label: "Today" },
  { value: "168", label: "Last 7 days" },
  { value: "all", label: "Everything kept" },
]

export function ActivityView() {
  const me = useMe()
  const admin = me.role === "admin"
  const [tab, setTab] = useState("log")
  const page = <ActivityLog onSwitch={admin ? () => setTab("switch") : undefined} />
  return (
    <>
      <PageHeader
        title="Activity"
        description={
          admin
            ? "Sign-ins, apps and sites on lab PCs, per student (ADR 0008). Every look at the log is recorded, with your name."
            : "Sign-ins, apps and sites in your rooms, today only. Every look at the log is recorded, with your name."
        }
      />
      {admin ? (
        <Tabs value={tab} onValueChange={(value) => setTab(String(value))}>
          <TabsList>
            <TabsTrigger value="log">Log</TabsTrigger>
            <TabsTrigger value="switch">On / off</TabsTrigger>
            <TabsTrigger value="lookups">Who looked</TabsTrigger>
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
  const recording = PARTS.filter((p) => me.activity.on.includes(p.part)).map((p) => p.title.toLowerCase())
  const { data: pcs } = useSWR<{ pcs: Pc[] }>("/pcs")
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
          <EmptyTitle>The activity log is off</EmptyTitle>
          <EmptyDescription>
            Nothing is recorded on the lab PCs.
            {onSwitch ? " Turn it on only once the school approves (ADR 0008)." : ""}
          </EmptyDescription>
        </EmptyHeader>
        {onSwitch && (
          <EmptyContent>
            <Button variant="outline" onClick={onSwitch}>
              Turn recording on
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
          {recording.length ? `Recording on lab PCs: ${recording.join(", ")}.` : "Recording is off."}
        </AlertDescription>
        {onSwitch && (
          <Button size="sm" variant="outline" onClick={onSwitch}>
            Turn on or off
          </Button>
        )}
      </Alert>
      <div className="flex flex-wrap items-center gap-2">
        <Input
          placeholder="Student username"
          value={userText}
          onChange={(e) => setUserText(e.target.value)}
          className="w-44"
          aria-label="Student username"
        />
        <SimpleSelect
          value={pc}
          onChange={setPc}
          label="PC"
          className="w-40"
          options={[{ value: ANY, label: "All PCs" }, ...(pcs?.pcs ?? []).filter((p) => p.role === "lab").map((p) => ({ value: p.name, label: p.name }))]}
        />
        <SimpleSelect
          value={part}
          onChange={(value) => setPart(value as ActivityPart | typeof ANY)}
          label="What"
          className="w-36"
          options={[{ value: ANY, label: "Everything" }, ...PARTS.map((p) => ({ value: p.part, label: p.title }))]}
        />
        {admin && (
          <SimpleSelect
            value={range}
            onChange={(value) => {
              setRange(value)
              setAnchor(Date.now())
            }}
            options={RANGES}
            label="When"
            className="w-40"
          />
        )}
        <Button variant="outline" onClick={() => mutate()} disabled={isValidating}>
          <RefreshCwIcon className={isValidating ? "animate-spin" : undefined} /> Refresh
        </Button>
        {data && (
          <span className="text-muted-foreground ml-auto text-sm">
            {data.entries.length} {data.entries.length === 1 ? "entry" : "entries"}
            {data.limited && " · your rooms, today"}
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
                <TableHead className="w-28">Time</TableHead>
                <TableHead>PC</TableHead>
                <TableHead>Student</TableHead>
                <TableHead>What</TableHead>
                <TableHead>Detail</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.entries.length === 0 && (
                <TableRow>
                  <TableCell colSpan={5} className="text-muted-foreground h-24 text-center">
                    Nothing recorded for this search.
                  </TableCell>
                </TableRow>
              )}
              {[...data.entries].reverse().map((entry) => (
                <Row key={entry.id} entry={entry} />
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </>
  )
}

function Row({ entry }: { entry: ActivityEntry }) {
  const what = WHAT[entry.kind]
  const student = entry.user.split("\\").pop()
  return (
    <TableRow>
      <TableCell className="text-muted-foreground tabular-nums">{isToday(entry.at) ? formatClock(entry.at) : formatTime(entry.at)}</TableCell>
      <TableCell>{entry.pc}</TableCell>
      <TableCell className="font-medium">{student}</TableCell>
      <TableCell>
        <span className="flex items-center gap-2">
          <what.icon className="text-muted-foreground size-4" />
          <span className="text-muted-foreground">{what.verb}</span>
          {entry.kind !== "sign-in" && entry.kind !== "sign-out" && <span className="font-medium">{entry.name}</span>}
        </span>
      </TableCell>
      <TableCell className="text-muted-foreground max-w-xs truncate" title={entry.detail ?? undefined}>
        {entry.kind === "web" ? (entry.detail ? `in ${entry.detail}` : "") : entry.kind.startsWith("app") ? entry.detail : ""}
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
            <TableHead className="w-36">Time</TableHead>
            <TableHead>Who</TableHead>
            <TableHead>Looked for</TableHead>
            <TableHead className="text-right">Entries</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {data.lookups.length === 0 && (
            <TableRow>
              <TableCell colSpan={4} className="text-muted-foreground h-24 text-center">
                Nobody has looked at the log yet.
              </TableCell>
            </TableRow>
          )}
          {data.lookups.map((x, i) => (
            <TableRow key={i}>
              <TableCell className="text-muted-foreground tabular-nums">{formatTime(x.at)}</TableCell>
              <TableCell className="font-medium">{x.by}</TableCell>
              <TableCell className="text-muted-foreground font-mono text-xs">{x.query || "everything"}</TableCell>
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
