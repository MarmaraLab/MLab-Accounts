"use client"

import { useState } from "react"
import Link from "next/link"
import useSWR from "swr"
import { toast } from "sonner"
import { CopyIcon } from "lucide-react"

import { passwordSignIn, send, type Pc, type RemoteCommand, type RemoteSsh, type RemoteState } from "@/lib/api"
import { formatClock, formatTime } from "@/lib/format"
import { useMe } from "@/components/session"
import { SimpleSelect } from "@/components/simple-select"
import { LoadError, TableSkeleton } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button, buttonVariants } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Separator } from "@/components/ui/separator"
import { Textarea } from "@/components/ui/textarea"

const KEY = "mlab-ssh-public-key"
const LIMITS = [
  { value: "60", label: "1 dakika" },
  { value: "300", label: "5 dakika" },
  { value: "1800", label: "30 dakika" },
]
const OPEN_FOR = [
  { value: "30", label: "30 dakika" },
  { value: "60", label: "1 saat" },
  { value: "240", label: "4 saat" },
  { value: "480", label: "8 saat" },
]

/** Outside the component: SWR starts its timer again whenever it's given another function. */
function refreshAfter(state?: RemoteState): number {
  const busy = state?.ssh?.state === "opening" || state?.ssh?.state === "closing" ||
    state?.commands.some((c) => c.state === "waiting" || c.state === "running")
  return busy ? 2000 : 15000
}

function failed(title: string, e: unknown) {
  toast.error(title, { description: e instanceof Error ? e.message : undefined })
}

/** What takes a session with a second factor, in one without. */
export function NeedsCode() {
  return (
    <div className="flex flex-col items-start gap-3 text-sm">
      <p>Doğrulama koduyla giriş gerekli.</p>
      <div className="flex gap-2">
        <Button size="sm" onClick={() => passwordSignIn()}>Şifre ve kodla gir</Button>
        <Link href="/account/" className={buttonVariants({ size: "sm", variant: "outline" })}>Hesabım</Link>
      </div>
    </div>
  )
}

/** Commands to one PC and temporary SSH (ADR 0032), for admins who signed in with a code. */
export function Remote({ pc }: { pc: Pc }) {
  const me = useMe()
  const path = `/pcs/${encodeURIComponent(pc.name)}`
  const { data, error, mutate } = useSWR<RemoteState>(me.strong ? `${path}/remote` : null, {
    refreshInterval: refreshAfter,
  })
  if (!me.strong)
    return <NeedsCode />
  if (error) return <LoadError error={error} />
  if (!data) return <TableSkeleton rows={3} />
  return (
    <div className="flex flex-col gap-5">
      <Command path={path} online={pc.online === true} onSent={() => void mutate()} />
      {data.commands.length > 0 && (
        <ul className="flex flex-col gap-4">
          {data.commands.map((c) => <Result key={c.id} command={c} />)}
        </ul>
      )}
      {data.sshReady && (
        <>
          <Separator />
          <Ssh path={path} online={pc.online === true} ssh={data.ssh} onChange={() => void mutate()} />
        </>
      )}
    </div>
  )
}

function Command({ path, online, onSent }: { path: string; online: boolean; onSent: () => void }) {
  const [script, setScript] = useState("")
  const [seconds, setSeconds] = useState("60")
  const [sending, setSending] = useState(false)
  return (
    <form
      className="grid gap-2"
      onSubmit={async (e) => {
        e.preventDefault()
        setSending(true)
        try {
          await send("POST", `${path}/remote`, { script, seconds: Number(seconds) })
          setScript("")
          onSent()
        } catch (err) {
          failed("Komut gönderilemedi", err)
        } finally {
          setSending(false)
        }
      }}
    >
      <Textarea
        value={script}
        onChange={(e) => setScript(e.target.value)}
        maxLength={8000}
        rows={3}
        spellCheck={false}
        className="font-mono md:text-xs"
        placeholder="PowerShell (SYSTEM)"
        aria-label="PowerShell komutu"
      />
      <div className="flex justify-end gap-2">
        <SimpleSelect value={seconds} onChange={setSeconds} options={LIMITS} label="En uzun süre" />
        <Button type="submit" disabled={!online || sending || !script.trim()}>Çalıştır</Button>
      </div>
    </form>
  )
}

const STATES: Record<Exclude<RemoteCommand["state"], "done">, string> = {
  waiting: "bekliyor", running: "çalışıyor", late: "alınmadı", lost: "yanıt gelmedi",
}
const ERRORS: Record<string, string> = {
  timeout: "süre doldu", off: "bilgisayarda kapalı", late: "geç ulaştı", stopped: "ajan yeniden başladı", bad: "geçersiz komut",
}

function Result({ command: c }: { command: RemoteCommand }) {
  const ok = c.state === "done" && !c.error && c.exitCode === 0
  const label = c.state !== "done" ? STATES[c.state] : c.error ? (ERRORS[c.error] ?? c.error) : ok ? "tamam" : `kod ${c.exitCode}`
  const bad = c.state === "late" || c.state === "lost" || (c.state === "done" && !ok)
  return (
    <li className="grid gap-1.5 text-sm">
      <div className="flex items-center justify-between gap-2">
        <span className="text-muted-foreground text-xs">{formatTime(c.at)} · {c.by}</span>
        <Badge variant={bad ? "destructive" : "secondary"}>{label}</Badge>
      </div>
      <pre className="max-h-24 overflow-auto font-mono text-xs break-words whitespace-pre-wrap">{c.script}</pre>
      {c.output.trim() && (
        <pre className="bg-muted max-h-72 overflow-auto rounded-md p-2 font-mono text-xs break-words whitespace-pre-wrap">
          {c.output.trimEnd()}
          {c.truncated && "\n…"}
        </pre>
      )}
    </li>
  )
}

function Ssh(props: { path: string; online: boolean; ssh: RemoteSsh | null; onChange: () => void }) {
  const [key, setKey] = useState(() => localStorage.getItem(KEY) ?? "")
  const [minutes, setMinutes] = useState("60")
  const [sending, setSending] = useState(false)
  const { ssh } = props

  async function change(open: boolean) {
    setSending(true)
    try {
      await send(open ? "POST" : "DELETE", `${props.path}/ssh`, open ? { publicKey: key, minutes: Number(minutes) } : undefined)
      if (open) localStorage.setItem(KEY, key)
      props.onChange()
    } catch (e) {
      failed(open ? "SSH açılamadı" : "SSH kapatılamadı", e)
    } finally {
      setSending(false)
    }
  }

  if (ssh?.state === "open") {
    const host = `[${ssh.address}]:${ssh.port}`
    return (
      <div className="grid gap-3 text-sm">
        <div className="flex items-center justify-between">
          <span className="font-medium">SSH açık · {formatClock(ssh.until)}</span>
          <Button size="sm" variant="destructive" disabled={sending} onClick={() => change(false)}>Kapat</Button>
        </div>
        <Copy label="Sunucudan" text={`ssh -p ${ssh.port} ${ssh.account}@${ssh.address}`} />
        <Copy label="known_hosts" text={`${host} ${ssh.hostKey}`} />
      </div>
    )
  }
  return (
    <form
      className="grid gap-2 text-sm"
      onSubmit={(e) => {
        e.preventDefault()
        void change(true)
      }}
    >
      <label className="grid gap-1.5">
        <span className="font-medium">SSH</span>
        <Input value={key} onChange={(e) => setKey(e.target.value)} spellCheck={false} className="font-mono md:text-xs"
               placeholder="ssh-ed25519 …" aria-label="Açık SSH anahtarı" />
      </label>
      {ssh?.state === "failed" && <p className="text-destructive text-xs break-words">Açılamadı: {ssh.error}</p>}
      <div className="flex justify-end gap-2">
        <SimpleSelect value={minutes} onChange={setMinutes} options={OPEN_FOR} label="Açık kalacağı süre" />
        <Button type="submit" variant="outline" disabled={!props.online || sending || !key.trim() || ssh?.state === "opening" || ssh?.state === "closing"}>
          {ssh?.state === "opening" ? "Açılıyor…" : ssh?.state === "closing" ? "Kapatılıyor…" : "Aç"}
        </Button>
      </div>
    </form>
  )
}

function Copy({ label, text }: { label: string; text: string }) {
  return (
    <div className="grid gap-1">
      <span className="text-muted-foreground text-xs">{label}</span>
      <div className="bg-muted flex items-center gap-2 rounded-md p-2">
        <code className="min-w-0 flex-1 text-xs break-all">{text}</code>
        <Button size="icon" variant="ghost" className="size-7" aria-label={`${label}: kopyala`}
                onClick={() => navigator.clipboard?.writeText(text).then(() => toast.success("Kopyalandı"), () => toast.error("Kopyalanamadı"))}>
          <CopyIcon />
        </Button>
      </div>
    </div>
  )
}
