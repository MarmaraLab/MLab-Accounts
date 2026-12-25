"use client"

import { useMemo, useRef, useState, type FormEvent, type Ref } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { FlagIcon, XIcon } from "lucide-react"

import { ACCOUNTS, send, type ActivityEntry, type Flag, type FlaggedStudent, type StudentList } from "@/lib/api"
import { formatTime } from "@/lib/format"
import { useMe } from "@/components/session"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Confirm } from "@/features/accounts/shared"
import { WHAT } from "@/features/activity/what"

/** The offline unlock's shared account (ADR 0005) is nobody in particular. */
const SHARED = "ogrenci"
const NONE: Flag[] = []

/** What's flagged about students (ADR 0027), the last flagged student first. */
export function useFlags() {
  const me = useMe()
  const { data, error } = useSWR<{ students: FlaggedStudent[] }>(me.role ? "/flags" : null, { refreshInterval: 15_000 })
  return useMemo(() => {
    const map = new Map((data?.students ?? []).map((s) => [s.account.toLowerCase(), s.entries]))
    const of = (account: string) => map.get(account.toLowerCase()) ?? NONE
    return {
      students: data?.students,
      error,
      of,
      /** Whether anyone signed in on this PC has something flagged. */
      on: (pc: { online: boolean | null; users: string[] }) => !!pc.online && pc.users.some((u) => of(u).length > 0),
    }
  }, [data, error])
}

/** Flagged students' PCs first; the rest stay in the order they were. */
export function flaggedFirst<T>(items: T[], flagged: (item: T) => boolean): T[] {
  return [...items.filter(flagged), ...items.filter((item) => !flagged(item))]
}

export function FlagMark({ entries }: { entries: Flag[] }) {
  if (!entries.length) return null
  return (
    <Badge className="bg-amber-500 text-black" title={`Son kayıt ${formatTime(entries[0].at)}`}>
      <FlagIcon /> {entries.length}
    </Badge>
  )
}

function useChange() {
  const { mutate } = useSWRConfig()
  const [busy, setBusy] = useState(false)
  async function change(work: () => Promise<unknown>, done: string): Promise<boolean> {
    setBusy(true)
    try {
      await work()
      toast.success(done)
      return true
    } catch (e) {
      toast.error("Yapılamadı", { description: e instanceof Error ? e.message : undefined })
      return false
    } finally {
      await mutate("/flags")
      setBusy(false)
    }
  }
  return { busy, change }
}

const pathOf = (account: string) => `/flags/${encodeURIComponent(account)}`

/** Keeps one activity log entry in the student's record. */
export function FlagActivity(props: { account: string; entry: ActivityEntry; flagged: Flag[] }) {
  const { account, entry } = props
  const { busy, change } = useChange()
  if (account.toLowerCase() === SHARED) return null
  const done = props.flagged.some((f) => f.activity === entry.id)
  return (
    <Button
      size="icon-sm"
      variant="ghost"
      disabled={busy || done}
      aria-label={done ? "İşaretli" : "İşaretle"}
      title={done ? "İşaretli" : "İşaretle"}
      onClick={() => void change(() => send("POST", pathOf(account), { activity: entry.id }), "İşaretlendi")}
    >
      <FlagIcon className={done ? "fill-amber-500 text-amber-500" : undefined} />
    </Button>
  )
}

/** A student's record: what was flagged and when, a new note, and clearing one entry or all. */
export function FlagCard({ account, input }: { account: string; input?: Ref<HTMLInputElement> }) {
  const entries = useFlags().of(account)
  const { busy, change } = useChange()
  const [note, setNote] = useState("")
  const [clearing, setClearing] = useState(false)
  if (account.toLowerCase() === SHARED) return null

  async function add(e: FormEvent) {
    e.preventDefault()
    if (await change(() => send("POST", pathOf(account), { note }), "Eklendi")) setNote("")
  }

  return (
    <section
      aria-label={`${account} takip kayıtları`}
      className={`grid gap-3 rounded-lg border p-3 text-sm ${entries.length ? "border-amber-500 bg-amber-500/10" : ""}`}
    >
      <div className="flex min-h-7 items-center gap-2">
        <h3 className="font-medium">Takip kayıtları</h3>
        <span className="text-muted-foreground font-mono">{account}</span>
        <FlagMark entries={entries} />
        {entries.length > 0 && (
          <Button size="sm" variant="ghost" className="ml-auto" disabled={busy} onClick={() => setClearing(true)}>
            Tümünü sil
          </Button>
        )}
      </div>
      {entries.length > 0 && (
        <ul className="grid max-h-60 gap-2 overflow-y-auto">
          {entries.map((f) => (
            <li key={f.id} className="flex items-start gap-2">
              <div className="grid min-w-0 flex-1 gap-0.5">
                {f.seen && <Seen seen={f.seen} />}
                {f.note && <span className="break-words">{f.note}</span>}
                <span className="text-muted-foreground text-xs">
                  Eklenme {formatTime(f.at)} · {f.by}
                </span>
              </div>
              <Button
                size="icon-sm"
                variant="ghost"
                disabled={busy}
                aria-label="Kaydı sil"
                onClick={() => void change(() => send("DELETE", `${pathOf(account)}/${f.id}`), "Silindi")}
              >
                <XIcon />
              </Button>
            </li>
          ))}
        </ul>
      )}
      <form onSubmit={add} className="flex gap-2">
        <Input
          ref={input}
          aria-label="Yeni not"
          placeholder="Not ekle"
          required
          maxLength={200}
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
        <Button type="submit" variant="outline" disabled={busy || !note.trim()}>
          Ekle
        </Button>
      </form>
      <Confirm
        open={clearing}
        onOpenChange={setClearing}
        title={`${account} için tüm kayıtlar silinsin mi?`}
        description={`${entries.length} kayıt silinir. Geri alınamaz.`}
        action="Tümünü sil"
        destructive
        onConfirm={async () => void (await change(() => send("DELETE", pathOf(account)), "Kayıtlar silindi"))}
      />
    </section>
  )
}

function Seen({ seen }: { seen: NonNullable<Flag["seen"]> }) {
  const what = WHAT[seen.kind]
  return (
    <span className="flex flex-wrap items-center gap-x-2">
      <what.icon className="text-muted-foreground size-4" />
      {seen.kind === "sign-in" || seen.kind === "sign-out" ? what.verb : <span className="font-medium">{seen.name}</span>}
      <span className="text-muted-foreground">
        {seen.pc}, {formatTime(seen.at)}
      </span>
    </span>
  )
}

/** The name behind a username, where the accounts service is set up. */
export function StudentName({ account, otherwise = null }: { account: string; otherwise?: string | null }) {
  const me = useMe()
  const { data } = useSWR<StudentList>(me.accounts.on ? `${ACCOUNTS}/students?q=${encodeURIComponent(account)}` : null, {
    refreshInterval: 0,
    revalidateOnFocus: false,
  })
  return data?.students.find((s) => s.username.toLowerCase() === account.toLowerCase())?.name ?? otherwise
}

export function FlagsDialog({ account, onClose }: { account: string | null; onClose: () => void }) {
  const note = useRef<HTMLInputElement>(null)
  return (
    <Dialog open={account !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-lg" initialFocus={note}>
        <DialogHeader>
          <DialogTitle>{account && <StudentName account={account} otherwise={account} />}</DialogTitle>
        </DialogHeader>
        {account && <FlagCard account={account} input={note} />}
      </DialogContent>
    </Dialog>
  )
}
