"use client"

/* eslint-disable @next/next/no-img-element -- the QR code is a data: SVG from the server */

import { useEffect, useState } from "react"
import { QrCodeIcon, RefreshCwIcon } from "lucide-react"

import { offlineCode, offlineEnrollment, type OfflineCode, type OfflineEnrollment } from "@/lib/api"
import { cn } from "@/lib/utils"
import { SimpleSelect } from "@/components/simple-select"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Skeleton } from "@/components/ui/skeleton"
import { Spinner } from "@/components/ui/spinner"

/**
 * A room's offline code (ADR 0005), in large digits with the time it has left; the next one is
 * fetched when it runs out. The code and the QR code live in this dialog only, and go when it closes.
 */
export function OfflineCodeDialog({ rooms, room, onClose }: { rooms: string[]; room: string; onClose: () => void }) {
  const [current, setCurrent] = useState(room)
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader className="flex-row flex-wrap items-center gap-2 pr-8">
          <DialogTitle>Derslik kodu</DialogTitle>
          {rooms.length > 1 ? (
            <SimpleSelect
              value={current}
              onChange={setCurrent}
              options={rooms.map((r) => ({ value: r, label: r }))}
              className="ml-auto w-40"
              label="Derslik"
            />
          ) : (
            <span className="text-muted-foreground ml-auto">{current}</span>
          )}
        </DialogHeader>
        {/* A new room starts afresh: its own code, and no QR code until asked. */}
        <CodePanel key={current} room={current} />
      </DialogContent>
    </Dialog>
  )
}

type Loaded = { code: OfflineCode; until: number } | { error: string }

function CodePanel({ room }: { room: string }) {
  const [loaded, setLoaded] = useState<Loaded | null>(null)
  const [round, setRound] = useState(0)
  const now = useNow(1000)
  const [qr, setQr] = useState<OfflineEnrollment | "loading" | { error: string } | null>(null)

  useEffect(() => {
    let live = true
    offlineCode(room).then(
      (code) => live && setLoaded({ code, until: Date.now() + code.secondsLeft * 1000 }),
      (e) => live && setLoaded({ error: message(e) }),
    )
    return () => {
      live = false
    }
  }, [room, round])

  // The next code, as soon as this one runs out.
  const until = loaded && "code" in loaded ? loaded.until : null
  useEffect(() => {
    if (until === null) return
    const id = window.setTimeout(() => setRound((n) => n + 1), Math.max(0, until - Date.now()) + 500)
    return () => window.clearTimeout(id)
  }, [until])

  async function showQr() {
    setQr("loading")
    try {
      setQr(await offlineEnrollment(room))
    } catch (e) {
      setQr({ error: message(e) })
    }
  }

  if (loaded === null) return <Skeleton className="h-28 w-full" />
  if ("error" in loaded)
    return (
      <div className="flex flex-col items-center gap-3 py-4">
        <span className="text-destructive text-sm">{loaded.error}</span>
        <Button variant="outline" size="sm" onClick={() => setRound((n) => n + 1)}>
          <RefreshCwIcon /> Tekrar dene
        </Button>
      </div>
    )

  const { code } = loaded
  const left = Math.max(0, Math.ceil((loaded.until - now) / 1000))
  const digits = code.code.slice(code.prefix.length)
  const half = Math.ceil(digits.length / 2)

  return (
    <>
      <div className="flex flex-col items-center gap-3 py-2">
        {/* No spaces in the text: copied, it's what students type. */}
        <div
          className={cn(
            "flex flex-wrap items-baseline justify-center gap-x-3 font-mono text-4xl font-semibold tracking-wider tabular-nums sm:text-5xl",
            left === 0 && "opacity-40",
          )}
          aria-label={`Kod ${code.code}`}
        >
          {code.prefix && <span className="text-muted-foreground">{code.prefix}</span>}
          <span>{digits.slice(0, half)}</span>
          <span>{digits.slice(half)}</span>
        </div>
        <div className="bg-muted h-1 w-full overflow-hidden rounded-full">
          <div
            className="bg-primary h-full rounded-full transition-[width] duration-1000 ease-linear"
            style={{ width: `${(left / code.step) * 100}%` }}
          />
        </div>
        <div className="text-muted-foreground flex w-full justify-between text-sm">
          <span>
            Kullanıcı: <span className="text-foreground font-mono">.\{code.account}</span>
          </span>
          <span className="tabular-nums">{left === 0 ? "yenileniyor" : `${clock(left)} kaldı`}</span>
        </div>
      </div>
      {qr === "loading" ? (
        <div className="flex justify-center py-6">
          <Spinner />
        </div>
      ) : qr && "error" in qr ? (
        <p className="text-destructive text-center text-sm">{qr.error}</p>
      ) : qr ? (
        <div className="flex flex-col items-center gap-2">
          <img src={qr.svg} alt={`${room} karekodu`} className="size-56 rounded-md" />
          <p className="text-muted-foreground text-center text-xs">Uygulamadaki kod buradakiyle aynı olmalı.</p>
          <p className="text-destructive text-center text-xs">Karekodu okutan herkes kesintide bu dersliği açabilir.</p>
        </div>
      ) : null}
      <DialogFooter>
        {qr && qr !== "loading" && !("error" in qr) ? (
          <Button variant="outline" onClick={() => setQr(null)}>
            <QrCodeIcon /> Karekodu gizle
          </Button>
        ) : (
          <Button variant="outline" onClick={showQr} disabled={qr === "loading"}>
            <QrCodeIcon /> Karekod
          </Button>
        )}
      </DialogFooter>
    </>
  )
}

/** The time now, updated every `ms`. */
function useNow(ms: number) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), ms)
    return () => window.clearInterval(id)
  }, [ms])
  return now
}

function clock(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`
}

function message(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}
