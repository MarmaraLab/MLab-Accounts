"use client"

/* eslint-disable @next/next/no-img-element -- screens change every few seconds or stream (MJPEG): plain images, not next/image */

import { useEffect, useMemo, useState } from "react"
import useSWR from "swr"
import { LockIcon, LockOpenIcon, MonitorOffIcon, MousePointer2Icon, RefreshCwIcon } from "lucide-react"
import { toast } from "sonner"

import { liveUrl, screenUrl, send, type Pc } from "@/lib/api"
import { openInVeyon, useTeacherApp } from "@/lib/teacher-app"
import { cn } from "@/lib/utils"
import { useMe } from "@/components/session"
import { SimpleSelect } from "@/components/simple-select"
import { LoadError, PageHeader } from "@/components/states"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Skeleton } from "@/components/ui/skeleton"
import { Spinner } from "@/components/ui/spinner"

const THUMB_WIDTH = 480
const THUMB_MS = 2000
const LIVE_WIDTH = 1280

/** A room's screens, refreshed every two seconds while the page is in view; one opens live. */
export function ScreensView() {
  const me = useMe()
  const { data, error, isLoading } = useSWR<{ pcs: Pc[] }>("/pcs", { refreshInterval: 10_000 })
  const [room, setRoom] = useState(me.rooms[0] ?? "")
  const [open, setOpen] = useState<string | null>(null)
  const visible = usePageVisible()
  const tick = useTick(THUMB_MS, visible && open === null)

  const pcs = useMemo(
    () =>
      (data?.pcs ?? [])
        .filter((pc) => pc.room === room && pc.role !== "teacher") // a teacher PC doesn't trust its room's key
        .sort((a, b) => a.name.localeCompare(b.name, "tr", { numeric: true })),
    [data, room],
  )
  const current = pcs.find((pc) => pc.name === open) ?? null

  return (
    <>
      <PageHeader title="Ekranlar">
        {me.rooms.length > 1 && (
          <SimpleSelect
            value={room}
            onChange={setRoom}
            options={me.rooms.map((r) => ({ value: r, label: r }))}
            className="w-44"
            label="Derslik"
          />
        )}
      </PageHeader>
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
            <button
              key={pc.name}
              type="button"
              onClick={() => pc.online && setOpen(pc.name)}
              disabled={!pc.online}
              className="group focus-visible:ring-ring flex flex-col gap-1.5 rounded-lg text-left outline-none focus-visible:ring-2 disabled:cursor-default"
            >
              <Thumb pc={pc} tick={tick} />
              <span className="flex min-w-0 items-baseline gap-2 px-0.5 text-sm">
                <span className="font-medium whitespace-nowrap">{pc.name}</span>
                <span className="text-muted-foreground truncate">{pc.online ? pc.users.join(", ") : "kapalı"}</span>
              </span>
            </button>
          ))}
        </Grid>
      )}
      {current && <LiveDialog pc={current} onClose={() => setOpen(null)} />}
    </>
  )
}

function Grid({ children }: { children: React.ReactNode }) {
  return <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-6">{children}</div>
}

function Thumb({ pc, tick }: { pc: Pc; tick: number }) {
  const [state, setState] = useState<"loading" | "ok" | "failed">("loading")
  if (!pc.online)
    return (
      <div className="bg-muted text-muted-foreground flex aspect-video items-center justify-center rounded-lg">
        <MonitorOffIcon className="size-6" />
      </div>
    )
  return (
    <div className="bg-muted ring-foreground/10 group-hover:ring-foreground/30 relative aspect-video overflow-hidden rounded-lg ring-1">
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

function LiveDialog({ pc, onClose }: { pc: Pc; onClose: () => void }) {
  const lockPath = `/pcs/${encodeURIComponent(pc.name)}/lock`
  const { data: lock, mutate } = useSWR<{ locked: boolean }>(lockPath)
  const app = useTeacherApp()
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
          {app.veyon && (
            <Button variant="outline" onClick={() => openInVeyon(pc.veyonHost)}>
              <MousePointer2Icon />
              Veyon&apos;da kontrol et
            </Button>
          )}
          <Button variant={lock?.locked ? "default" : "outline"} onClick={toggleLock} disabled={busy || !lock}>
            {lock?.locked ? <LockOpenIcon /> : <LockIcon />}
            {lock?.locked ? "Kilidi aç" : "Ekranı kilitle"}
          </Button>
        </DialogFooter>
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
