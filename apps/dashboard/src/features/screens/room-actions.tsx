"use client"

import { useState, type FormEvent, type ReactNode } from "react"
import Link from "next/link"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import {
  ChevronDownIcon,
  GlobeIcon,
  KeyboardIcon,
  LockIcon,
  LockOpenIcon,
  LogOutIcon,
  MessageSquareTextIcon,
  PowerIcon,
  RocketIcon,
  RotateCwIcon,
} from "lucide-react"

import { roomAction, type Pc, type Program, type RoomAction, type RoomActionOutcome, type SentMessage } from "@/lib/api"
import { formatTime } from "@/lib/format"
import { useMe } from "@/components/session"
import { SimpleSelect } from "@/components/simple-select"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import { Spinner } from "@/components/ui/spinner"
import { Textarea } from "@/components/ui/textarea"

const MAX_MESSAGE = 500

/** How a PC the action was done on is counted, as the server records it. */
const DONE: Record<RoomAction, string> = {
  lock: "kilitlendi",
  "input-lock": "kilitlendi",
  unlock: "kilit açıldı",
  message: "gönderildi",
  website: "açıldı",
  program: "başlatıldı",
  logoff: "oturum kapatıldı",
  reboot: "yeniden başlatıldı",
  shutdown: "kapatıldı",
}
const SKIPPED = [
  ["off", "kapalı"],
  ["nokey", "anahtar yok"],
  ["empty", "boş"],
] as const
const FAILED = [
  ["unreachable", "ulaşılamadı"],
  ["failed", "başarısız"],
  ["timeout", "zaman aşımı"],
] as const

/**
 * One toast with counts: "27 kilitlendi · 2 kapalı · 1 ulaşılamadı: LAB1-04". PCs are named only when
 * they failed. Teacher PCs, which the server always skips, aren't on this page and aren't counted.
 */
function report(out: RoomActionOutcome) {
  const parts: string[] = []
  const done = out.counts.done ?? 0
  if (done) parts.push(`${done} ${DONE[out.action]}`)
  for (const [key, label] of SKIPPED) if (out.counts[key]) parts.push(`${out.counts[key]} ${label}`)
  let failed = 0
  for (const [key, label] of FAILED) {
    const names = out.results.filter((r) => r.result === key).map((r) => r.pc)
    if (!names.length) continue
    failed += names.length
    parts.push(`${names.length} ${label}: ${names.slice(0, 5).join(", ")}${names.length > 5 ? " …" : ""}`)
  }
  const text = parts.join(" · ") || "Bilgisayar yok."
  if (failed) toast.warning(text)
  else if (done) toast.success(text)
  else toast.info(text)
}

type Asking = "message" | "website" | "program" | "logoff" | "reboot" | "shutdown"
type Extra = { text?: string; url?: string; program?: number }

/**
 * Room actions (ADR 0016): the bar above a room's screens, or the live view's menu for its one PC.
 * `pcs` are the PCs it acts on as this page shows them, for the confirmation's count; `ticked` go
 * to the server, none meaning the whole room. The server checks who may, and skips teacher PCs and
 * PCs that are off, have no key or have nobody signed in.
 */
export function RoomActions(props: {
  room: string
  pcs: Pc[]
  ticked: string[]
  /** What the dialogs say it acts on: the room, the ticked PCs, or the one PC. */
  scope: string
  /** The live view: everything in the menu, next to its own lock button. */
  live?: boolean
  onDone?: () => void
}) {
  const { room, pcs, ticked, live } = props
  const { mutate } = useSWRConfig()
  const [running, setRunning] = useState<RoomAction | null>(null)
  const [asking, setAsking] = useState<Asking | null>(null)
  const busy = running !== null
  const online = pcs.filter((pc) => pc.online)
  const signedIn = online.filter((pc) => pc.users.length > 0)

  /** Runs an action and shows its toast; false if the server refused it, so a dialog stays open. */
  async function run(action: RoomAction, extra: Extra = {}): Promise<boolean> {
    setRunning(action)
    try {
      report(await roomAction(room, { action, ...(ticked.length ? { pcs: ticked } : {}), ...extra }))
      return true
    } catch (e) {
      toast.error("Yapılamadı", { description: e instanceof Error ? e.message : undefined })
      return false
    } finally {
      setRunning(null)
      void mutate("/pcs")
      props.onDone?.()
    }
  }

  const close = () => setAsking(null)
  return (
    <>
      {!live && (
        <>
          <Button size="sm" variant="outline" disabled={busy} onClick={() => void run("lock")}>
            {running === "lock" ? <Spinner /> : <LockIcon />} Ekranları kilitle
          </Button>
          <Button size="sm" variant="outline" disabled={busy} onClick={() => void run("unlock")}>
            {running === "unlock" ? <Spinner /> : <LockOpenIcon />} Kilitleri aç
          </Button>
        </>
      )}
      <DropdownMenu>
        <DropdownMenuTrigger disabled={busy} render={<Button size={live ? "default" : "sm"} variant="outline" />}>
          {busy && running !== "lock" && running !== "unlock" ? <Spinner /> : null}
          Diğer <ChevronDownIcon />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="min-w-52">
          {live && (
            <DropdownMenuItem onClick={() => void run("unlock")}>
              <LockOpenIcon /> Kilitleri aç
            </DropdownMenuItem>
          )}
          <DropdownMenuItem onClick={() => void run("input-lock")}>
            <KeyboardIcon /> Klavye ve fareyi kilitle
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem onClick={() => setAsking("message")}>
            <MessageSquareTextIcon /> Mesaj gönder
          </DropdownMenuItem>
          <DropdownMenuItem onClick={() => setAsking("website")}>
            <GlobeIcon /> Web sitesi aç
          </DropdownMenuItem>
          <DropdownMenuItem onClick={() => setAsking("program")}>
            <RocketIcon /> Program başlat
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem onClick={() => setAsking("logoff")}>
            <LogOutIcon /> Oturumu kapat
          </DropdownMenuItem>
          <DropdownMenuItem onClick={() => setAsking("reboot")}>
            <RotateCwIcon /> Yeniden başlat
          </DropdownMenuItem>
          <DropdownMenuItem variant="destructive" onClick={() => setAsking("shutdown")}>
            <PowerIcon /> Kapat
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>

      {asking === "message" && <MessageDialog scope={props.scope} onClose={close} onSend={(text) => run("message", { text })} />}
      {asking === "website" && <WebsiteDialog scope={props.scope} onClose={close} onOpen={(url) => run("website", { url })} />}
      {asking === "program" && (
        <ProgramDialog scope={props.scope} onClose={close} onStart={(program) => run("program", { program })} />
      )}
      {asking === "logoff" && (
        <Confirm
          title={`${signedIn.length} bilgisayarda oturum kapatılsın mı?`}
          warn={signedIn.length > 0}
          count={signedIn.length}
          action="Oturumu kapat"
          onClose={close}
          onConfirm={() => run("logoff")}
        />
      )}
      {asking === "reboot" && (
        <Confirm
          title={`${online.length} bilgisayar yeniden başlatılsın mı?`}
          warn={signedIn.length > 0}
          count={online.length}
          action="Yeniden başlat"
          onClose={close}
          onConfirm={() => run("reboot")}
        />
      )}
      {asking === "shutdown" && (
        <Confirm
          title={`${online.length} bilgisayar kapatılsın mı?`}
          warn={signedIn.length > 0}
          count={online.length}
          action="Kapat"
          onClose={close}
          onConfirm={() => run("shutdown")}
        />
      )}
    </>
  )
}

/** A dialog whose form runs the action; it stays open, busy, until the server answers. */
function ActionDialog(props: {
  title: string
  scope: string
  action: string
  ready: boolean
  onClose: () => void
  onSubmit: () => Promise<boolean>
  children: ReactNode
}) {
  const [busy, setBusy] = useState(false)
  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    const ok = await props.onSubmit()
    setBusy(false)
    if (ok) props.onClose()
  }
  return (
    <Dialog open onOpenChange={(open) => !open && !busy && props.onClose()}>
      <DialogContent className="sm:max-w-md">
        <form onSubmit={(e) => void submit(e)} className="grid gap-4">
          <DialogHeader>
            <DialogTitle>{props.title}</DialogTitle>
            <DialogDescription>{props.scope}</DialogDescription>
          </DialogHeader>
          {props.children}
          <DialogFooter>
            <Button type="button" variant="outline" disabled={busy} onClick={props.onClose}>
              Vazgeç
            </Button>
            <Button type="submit" disabled={busy || !props.ready}>
              {busy && <Spinner />} {props.action}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function MessageDialog(props: { scope: string; onClose: () => void; onSend: (text: string) => Promise<boolean> }) {
  const { mutate } = useSWRConfig()
  const [text, setText] = useState("")
  // The sender's own messages of the last 7 days: the server keeps them that long, and no longer.
  const { data } = useSWR<{ messages: SentMessage[] }>("/messages")
  const recent = data?.messages.slice(0, 5) ?? []
  return (
    <ActionDialog
      title="Mesaj gönder"
      scope={props.scope}
      action="Gönder"
      ready={text.trim().length > 0}
      onClose={props.onClose}
      onSubmit={async () => {
        const ok = await props.onSend(text.trim())
        if (ok) void mutate("/messages")
        return ok
      }}
    >
      <div className="grid gap-1.5">
        <Textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            // As in chat apps: Enter sends, Shift+Enter starts a new line.
            if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing) return
            e.preventDefault()
            // The button itself: disabled (no text, or still sending), it does nothing.
            e.currentTarget.form?.querySelector<HTMLButtonElement>("[type=submit]")?.click()
          }}
          maxLength={MAX_MESSAGE}
          rows={4}
          autoFocus
          aria-label="Mesaj"
        />
        <span className="text-muted-foreground text-right text-xs tabular-nums">
          {text.length}/{MAX_MESSAGE}
        </span>
      </div>
      {recent.length > 0 && (
        <div className="grid gap-1">
          <span className="text-muted-foreground text-xs font-medium">Son mesajlar</span>
          {recent.map((m) => (
            <button
              key={m.id}
              type="button"
              onClick={() => setText(m.text)}
              className="hover:bg-muted focus-visible:ring-ring flex min-w-0 flex-col rounded-md px-2 py-1 text-left text-sm outline-none focus-visible:ring-2"
            >
              <span className="truncate">{m.text}</span>
              <span className="text-muted-foreground text-xs">
                {formatTime(m.at)} · {m.room}
              </span>
            </button>
          ))}
        </div>
      )}
    </ActionDialog>
  )
}

function WebsiteDialog(props: { scope: string; onClose: () => void; onOpen: (url: string) => Promise<boolean> }) {
  const [url, setUrl] = useState("")
  return (
    <ActionDialog
      title="Web sitesi aç"
      scope={props.scope}
      action="Aç"
      ready={url.trim().length > 0}
      onClose={props.onClose}
      onSubmit={() => props.onOpen(url.trim())}
    >
      <Input
        value={url}
        onChange={(e) => setUrl(e.target.value)}
        placeholder="eba.gov.tr"
        inputMode="url"
        autoComplete="off"
        spellCheck={false}
        autoFocus
        aria-label="Adres"
      />
    </ActionDialog>
  )
}

function ProgramDialog(props: { scope: string; onClose: () => void; onStart: (program: number) => Promise<boolean> }) {
  const me = useMe()
  const { data, error } = useSWR<{ programs: Program[] }>("/programs")
  const programs = [...(data?.programs ?? [])].sort((a, b) => a.name.localeCompare(b.name, "tr"))
  const [chosen, setChosen] = useState("")
  const program = programs.find((p) => String(p.id) === chosen) ?? programs[0]
  return (
    <ActionDialog
      title="Program başlat"
      scope={props.scope}
      action="Başlat"
      ready={program !== undefined}
      onClose={props.onClose}
      onSubmit={() => props.onStart(program!.id)}
    >
      {error ? (
        <p className="text-destructive text-sm">{error instanceof Error ? error.message : String(error)}</p>
      ) : !data ? (
        <Spinner />
      ) : programs.length === 0 ? (
        <p className="text-muted-foreground text-sm">
          Program listesi boş.
          {me.role === "admin" && (
            <>
              {" "}
              <Link href="/programs/" className="text-foreground underline underline-offset-4">
                Programlar
              </Link>
            </>
          )}
        </p>
      ) : (
        <SimpleSelect
          value={String(program!.id)}
          onChange={setChosen}
          options={programs.map((p) => ({ value: String(p.id), label: p.name }))}
          className="w-full"
          label="Program"
        />
      )}
    </ActionDialog>
  )
}

/** Sign-out, restart and shut-down ask first: Veyon forces them, and open programs close unsaved. */
function Confirm(props: {
  title: string
  warn: boolean
  count: number
  action: string
  onClose: () => void
  onConfirm: () => Promise<boolean>
}) {
  const [busy, setBusy] = useState(false)
  async function confirm() {
    setBusy(true)
    const ok = await props.onConfirm()
    setBusy(false)
    if (ok) props.onClose()
  }
  return (
    <Dialog open onOpenChange={(open) => !open && !busy && props.onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{props.title}</DialogTitle>
          {props.warn && <DialogDescription>Kaydedilmemiş işler kaybolur.</DialogDescription>}
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" disabled={busy} onClick={props.onClose}>
            Vazgeç
          </Button>
          <Button variant="destructive" disabled={busy || props.count === 0} onClick={() => void confirm()}>
            {busy && <Spinner />} {props.action}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
