"use client"

/* eslint-disable @next/next/no-img-element -- screens change every few seconds or stream (MJPEG): plain images, not next/image */

import { useEffect, useMemo, useState } from "react"
import useSWR from "swr"
import { FlagIcon, LockIcon, LockOpenIcon, MonitorCogIcon, MonitorOffIcon, MousePointer2Icon, RefreshCwIcon, XIcon } from "lucide-react"
import { toast } from "sonner"

import { liveUrl, screenUrl, send, type Pc } from "@/lib/api"
import { openInVeyon, openMaster, useTeacherApp } from "@/lib/teacher-app"
import { cn } from "@/lib/utils"
import { useMe } from "@/components/session"
import { SimpleSelect } from "@/components/simple-select"
import { LoadError, PageHeader } from "@/components/states"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Skeleton } from "@/components/ui/skeleton"
import { Spinner } from "@/components/ui/spinner"
import { FlagMark, flaggedFirst, FlagsDialog, useFlags } from "@/features/flags/flags"
import { RoomActions } from "./room-actions"

const THUMB_WIDTH = 480
const THUMB_MS = 2000
const LIVE_WIDTH = 1280

/**
 * A room's screens, refreshed every two seconds while the page is in view; one opens live. The bar
 * above them acts on the whole room, or on the ticked PCs (ADR 0016).
 */
export function ScreensView() {
  const me = useMe()
  const app = useTeacherApp()
  const { data, error, isLoading } = useSWR<{ pcs: Pc[] }>("/pcs", { refreshInterval: 10_000 })
  const flags = useFlags()
  const [room, setRoom] = useState(me.rooms[0] ?? "")
  const [open, setOpen] = useState<string | null>(null)
  const [ticked, setTicked] = useState<ReadonlySet<string>>(new Set())
  const visible = usePageVisible()
  const tick = useTick(THUMB_MS, visible && open === null)

  const pcs = useMemo(
    () =>
      flaggedFirst(
        (data?.pcs ?? [])
          .filter((pc) => pc.room === room && pc.role !== "teacher") // a teacher PC doesn't trust its room's key
          .sort((a, b) => a.name.localeCompare(b.name, "tr", { numeric: true })),
        flags.on,
      ),
    [data, room, flags],
  )
  const current = pcs.find((pc) => pc.name === open) ?? null
  const chosen = pcs.filter((pc) => ticked.has(pc.name))
  const toggle = (name: string, on: boolean) =>
    setTicked((old) => {
      const next = new Set(old)
      if (on) next.add(name)
      else next.delete(name)
      return next
    })

  return (
    <>
      <PageHeader title="Ekranlar">
        {app.master && (
          <Button variant="outline" onClick={openMaster}>
            <MonitorCogIcon /> Veyon Master
          </Button>
        )}
        {me.rooms.length > 1 && (
          <SimpleSelect
            value={room}
            onChange={(r) => {
              setRoom(r)
              setTicked(new Set())
            }}
            options={me.rooms.map((r) => ({ value: r, label: r }))}
            className="w-44"
            label="Derslik"
          />
        )}
      </PageHeader>
      {room && pcs.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          {chosen.length > 0 && (
            <>
              <span className="text-sm font-medium">{chosen.length} seçili</span>
              <Button size="icon-sm" variant="ghost" aria-label="Seçimi kaldır" onClick={() => setTicked(new Set())}>
                <XIcon />
              </Button>
            </>
          )}
          <RoomActions
            room={room}
            pcs={chosen.length ? chosen : pcs}
            ticked={chosen.map((pc) => pc.name)}
            scope={chosen.length ? `${room} · ${chosen.length} bilgisayar` : room}
          />
        </div>
      )}
      {error ? (
        <LoadError error={error} />
      ) : !room ? (
        <p className="text-muted-foreground text-sm">Derslik yok.</p>
      ) : isLoading ? (
        <Grid>
          {Array.from({ length: 6 }, (_, i) => (
            <Skeleton key={i} className="aspect-video rounded-lg" />
          ))}
        </Grid>
      ) : pcs.length === 0 ? (
        <p className="text-muted-foreground text-sm">Bu derslikte bilgisayar yok.</p>
      ) : (
        <Grid>
          {pcs.map((pc) => (
            <div key={pc.name} className="relative">
              <button
                type="button"
                onClick={() => pc.online && setOpen(pc.name)}
                disabled={!pc.online}
                className="group focus-visible:ring-ring flex w-full flex-col gap-1.5 rounded-lg text-left outline-none focus-visible:ring-2 disabled:cursor-default"
              >
                <Thumb pc={pc} tick={tick} ticked={ticked.has(pc.name)} flagged={flags.on(pc)} />
                <span className="flex min-w-0 items-baseline gap-2 px-0.5 text-sm">
                  <span className="font-medium whitespace-nowrap">{pc.name}</span>
                  <span className="text-muted-foreground truncate">{pc.online ? pc.users.join(", ") : "kapalı"}</span>
                  {pc.online && <FlagMark entries={pc.users.flatMap(flags.of)} />}
                </span>
              </button>
              {/* Outside the button: a tick box can't sit inside another control. */}
              <Checkbox
                checked={ticked.has(pc.name)}
                onCheckedChange={(on) => toggle(pc.name, on)}
                aria-label={`${pc.name} seç`}
                className="bg-background/90 dark:bg-background/90 absolute top-2 left-2 shadow-sm"
              />
            </div>
          ))}
        </Grid>
      )}
      {current && <LiveDialog pc={current} room={room} onClose={() => setOpen(null)} />}
    </>
  )
}

function Grid({ children }: { children: React.ReactNode }) {
  return <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-6">{children}</div>
}

function Thumb({ pc, tick, ticked, flagged }: { pc: Pc; tick: number; ticked: boolean; flagged: boolean }) {
  const [state, setState] = useState<"loading" | "ok" | "failed">("loading")
  if (!pc.online)
    return (
      <div
        className={cn(
          "bg-muted text-muted-foreground flex aspect-video items-center justify-center rounded-lg",
          ticked && "ring-primary ring-2",
        )}
      >
        <MonitorOffIcon className="size-6" />
      </div>
    )
  return (
    <div
      className={cn(
        "bg-muted ring-foreground/10 group-hover:ring-foreground/30 relative aspect-video overflow-hidden rounded-lg ring-1",
        ticked && "ring-primary group-hover:ring-primary ring-2",
        // Outside the ring, so a ticked one shows both.
        flagged && "outline-3 outline-offset-2 outline-amber-500",
      )}
    >
      {/* A new address every tick; the browser keeps the last picture until the next one has loaded. */}
      <img
        src={screenUrl(pc.name, THUMB_WIDTH, tick)}
        alt=""
        className={cn("size-full object-contain", state !== "ok" && "invisible")}
        onLoad={() => setState("ok")}
        onError={() => setState("failed")}
      />
      {state === "loading" && (
        <div className="absolute inset-0 flex items-center justify-center">
          <Spinner />
        </div>
      )}
      {state === "failed" && (
        <div className="text-muted-foreground absolute inset-0 flex items-center justify-center text-xs">
          Ekran alınamadı
        </div>
      )}
    </div>
  )
}

function LiveDialog({ pc, room, onClose }: { pc: Pc; room: string; onClose: () => void }) {
  const lockPath = `/pcs/${encodeURIComponent(pc.name)}/lock`
  const { data: lock, mutate } = useSWR<{ locked: boolean }>(lockPath)
  const app = useTeacherApp()
  const flags = useFlags()
  const [record, setRecord] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [failed, setFailed] = useState(false)

  async function toggleLock() {
    if (!lock) return
    setBusy(true)
    try {
      await mutate(await send<{ locked: boolean }>("PUT", lockPath, { locked: !lock.locked }), { revalidate: false })
    } catch (e) {
      toast.error("Kilit değiştirilemedi", { description: e instanceof Error ? e.message : undefined })
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-5xl">
        <DialogHeader>
          <DialogTitle>
            {pc.name}
            {pc.users.length > 0 && <span className="text-muted-foreground font-normal"> · {pc.users.join(", ")}</span>}
          </DialogTitle>
        </DialogHeader>
        <div className="bg-muted relative aspect-video overflow-hidden rounded-md">
          {/* Closing the dialog removes the image, which ends the stream on the server. */}
          <img
            key={attempt}
            src={`${liveUrl(pc.name, LIVE_WIDTH)}&a=${attempt}`}
            alt={`${pc.name} ekranı`}
            className="size-full object-contain"
            onError={() => setFailed(true)}
          />
          {failed && (
            <div className="bg-muted absolute inset-0 flex flex-col items-center justify-center gap-3">
              <span className="text-muted-foreground text-sm">Görüntü alınamadı</span>
              <Button
                variant="outline"
                size="sm"
                onClick={() => {
                  setFailed(false)
                  setAttempt((n) => n + 1)
                }}
              >
                <RefreshCwIcon /> Tekrar dene
              </Button>
            </div>
          )}
        </div>
        <DialogFooter>
          {pc.users.map((user) => (
            <Button key={user} variant="outline" onClick={() => setRecord(user)}>
              <FlagIcon /> Takip{pc.users.length > 1 && ` (${user})`} <FlagMark entries={flags.of(user)} />
            </Button>
          ))}
          {app.veyon && (
            <Button variant="outline" onClick={() => openInVeyon(pc.veyonHost)}>
              <MousePointer2Icon />
              Veyon&apos;da kontrol et
            </Button>
          )}
          {/* The same actions for this one PC; after one, the lock button shows the PC's own state. */}
          <RoomActions room={room} pcs={[pc]} ticked={[pc.name]} scope={pc.name} live onDone={() => void mutate()} />
          <Button variant={lock?.locked ? "default" : "outline"} onClick={toggleLock} disabled={busy || !lock}>
            {lock?.locked ? <LockOpenIcon /> : <LockIcon />}
            {lock?.locked ? "Kilidi aç" : "Ekranı kilitle"}
          </Button>
        </DialogFooter>
        <FlagsDialog account={record} onClose={() => setRecord(null)} />
      </DialogContent>
    </Dialog>
  )
}

/** Whether the page is in view: thumbnails stop refreshing in a background tab. */
function usePageVisible() {
  const [visible, setVisible] = useState(true)
  useEffect(() => {
    const update = () => setVisible(document.visibilityState === "visible")
    update()
    document.addEventListener("visibilitychange", update)
    return () => document.removeEventListener("visibilitychange", update)
  }, [])
  return visible
}

/** A number that goes up every `ms` while `running`. */
function useTick(ms: number, running: boolean) {
  const [tick, setTick] = useState(() => Date.now())
  useEffect(() => {
    if (!running) return
    const id = window.setInterval(() => setTick(Date.now()), ms)
    return () => window.clearInterval(id)
  }, [ms, running])
  return tick
}
