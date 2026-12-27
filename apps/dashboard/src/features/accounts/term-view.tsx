"use client"

import { useRef, useState } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { EraserIcon, FileUpIcon, TriangleAlertIcon, XIcon } from "lucide-react"

import { ACCOUNTS, send, upload, type KeptFile, type Outcome, type Term } from "@/lib/api"
import { plural } from "@/lib/format"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card"
import { Checkbox } from "@/components/ui/checkbox"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Spinner } from "@/components/ui/spinner"
import { Switch } from "@/components/ui/switch"
import { Confirm, errorText } from "@/features/accounts/shared"

const TERM = `${ACCOUNTS}/term`

/** Between school years: when leavers are deleted, and whose files stay (ADR 0030). */
export function TermView() {
  const { data, error } = useSWR<Term>(TERM)
  return (
    <>
      <PageHeader title="Dönem sonu" />
      {error ? (
        <LoadError error={error} />
      ) : !data ? (
        <TableSkeleton rows={4} />
      ) : (
        <div className="grid max-w-2xl gap-4">
          <Leavers key={String(data.leaverDays)} term={data} />
          <Files term={data} />
        </div>
      )}
    </>
  )
}

function useRefresh() {
  const { mutate } = useSWRConfig()
  return () => mutate((key) => typeof key === "string" && key.startsWith(ACCOUNTS))
}

/** Whole days since the day an account was disabled, by the calendar. */
function daysSince(day: string): number {
  const today = new Date()
  return Math.round((Date.UTC(today.getFullYear(), today.getMonth(), today.getDate()) - Date.parse(`${day}T00:00:00Z`)) / 86400000)
}

function Leavers({ term }: { term: Term }) {
  const refresh = useRefresh()
  const [on, setOn] = useState(term.leaverDays !== null)
  const [days, setDays] = useState(String(term.leaverDays ?? 30))
  const [busy, setBusy] = useState(false)
  const [asking, setAsking] = useState(false)
  const count = Number(days)
  const valid = !on || (/^[0-9]+$/.test(days) && count >= 1 && count <= 3650)
  const wanted = on ? count : null
  const due = on && valid ? term.leavers.filter((day) => day && daysSince(day) >= count).length : 0

  async function save() {
    setBusy(true)
    try {
      await send("PATCH", TERM, { leaverDays: wanted })
      await refresh()
      toast.success("Kaydedildi")
    } catch (e) {
      toast.error("Kaydedilemedi", { description: errorText(e) })
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Ayrılan öğrenciler</CardTitle>
        <CardDescription>{plural(term.leavers.length, "devre dışı hesap")}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-wrap items-center gap-3">
        <Label className="font-normal">
          <Switch checked={on} onCheckedChange={setOn} /> Kendiliğinden sil
        </Label>
        {on && (
          <Label className="font-normal">
            <Input
              className="w-20"
              inputMode="numeric"
              value={days}
              onChange={(e) => setDays(e.target.value.trim())}
              aria-label="Kaç gün sonra"
            />
            gün sonra
          </Label>
        )}
      </CardContent>
      <CardFooter>
        <Button
          disabled={busy || !valid || wanted === term.leaverDays}
          onClick={() => (due > 0 ? setAsking(true) : void save())}
        >
          {busy && <Spinner />} Kaydet
        </Button>
      </CardFooter>
      <Confirm
        open={asking}
        onOpenChange={setAsking}
        title={`${plural(due, "hesap")} hemen silinsin mi?`}
        description="Süreleri bu ayarla doluyor. Dosyaları da silinir, geri alınamaz."
        action="Kaydet ve sil"
        destructive
        onConfirm={save}
      />
    </Card>
  )
}

function Files({ term }: { term: Term }) {
  const refresh = useRefresh()
  const picker = useRef<HTMLInputElement>(null)
  const [reading, setReading] = useState(false)
  const [file, setFile] = useState<KeptFile | null>(null)
  const [asking, setAsking] = useState(false)
  const [progress, setProgress] = useState<number | null>(null)

  async function read(chosen: File) {
    setReading(true)
    try {
      setFile(await upload<KeptFile>(`${TERM}/kept/read?${new URLSearchParams({ name: chosen.name })}`, chosen))
    } catch (e) {
      toast.error("Dosya okunamadı", { description: errorText(e) })
    } finally {
      setReading(false)
    }
  }

  async function drop(username: string) {
    try {
      await send<Outcome>("PATCH", `${ACCOUNTS}/students/${username}`, { keepFiles: false })
      await refresh()
    } catch (e) {
      toast.error("Değiştirilemedi", { description: errorText(e) })
    }
  }

  async function clear() {
    const all = term.clear // as confirmed, whatever changes meanwhile; the server refuses anyone marked since
    let done = 0
    setProgress(0)
    try {
      for (let i = 0; i < all.length; i += term.batch) {
        const part = all.slice(i, i + term.batch)
        done += (await send<{ done: number }>("POST", `${TERM}/clear`, { usernames: part })).done
        setProgress(i + part.length)
      }
      toast.success(`${plural(done, "öğrencinin")} dosyaları temizlendi`)
    } catch (e) {
      toast.error(`${plural(done, "öğrenciden")} sonra durdu`, { description: errorText(e) })
    } finally {
      setProgress(null)
      void refresh()
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Öğrenci dosyaları</CardTitle>
        <CardDescription>İşaretli öğrenciler dışında herkesin H: klasörü boşaltılır. Hesaplar ve şifreler kalır.</CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-sm font-medium">Dosyaları saklanan {plural(term.kept.length, "öğrenci")}</span>
          <input
            ref={picker}
            type="file"
            accept=".xlsx,.xls,.csv"
            className="hidden"
            aria-label="Saklanacakların listesi"
            onChange={(e) => {
              const chosen = e.target.files?.[0]
              e.target.value = ""
              if (chosen) void read(chosen)
            }}
          />
          <Button size="sm" variant="outline" disabled={reading} onClick={() => picker.current?.click()}>
            {reading ? <Spinner /> : <FileUpIcon />} Excel&apos;den seç
          </Button>
        </div>
        {term.kept.length > 0 && (
          <ul className="max-h-64 divide-y overflow-auto rounded-lg border text-sm">
            {term.kept.map((s) => (
              <li key={s.username} className="flex items-center gap-3 px-3 py-1">
                <span className="w-16 font-mono">{s.username}</span>
                <span className="flex-1">{s.name}</span>
                <span className="text-muted-foreground">{s.status === "active" ? s.class : "devre dışı"}</span>
                <Button size="icon-sm" variant="ghost" aria-label={`${s.name} saklanmasın`} onClick={() => void drop(s.username)}>
                  <XIcon />
                </Button>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
      <CardFooter className="gap-3">
        <Button variant="destructive" disabled={progress !== null || term.clear.length === 0} onClick={() => setAsking(true)}>
          {progress !== null ? <Spinner /> : <EraserIcon />} {plural(term.clear.length, "öğrencinin")} dosyalarını temizle
        </Button>
        {progress !== null && (
          <span className="text-muted-foreground text-sm tabular-nums">
            {progress}/{term.clear.length}, sayfayı kapatmayın
          </span>
        )}
      </CardFooter>
      <Confirm
        open={asking}
        onOpenChange={setAsking}
        title={`${plural(term.clear.length, "öğrencinin")} dosyaları silinsin mi?`}
        description="Devre dışı olanlar da dahil. Geri alınamaz."
        action="Dosyaları sil"
        destructive
        typed={term.clear.length}
        onConfirm={async () => void clear()}
      />
      <KeptDialog key={file ? "open" : "closed"} file={file} before={term.kept.length} onClose={() => setFile(null)} />
    </Card>
  )
}

function KeptDialog({ file, before, onClose }: { file: KeptFile | null; before: number; onClose: () => void }) {
  const refresh = useRefresh()
  const [only, setOnly] = useState(false)
  const [busy, setBusy] = useState(false)
  if (!file) return null
  const skipped = [
    ...file.other.map((r) => `${r.number} ${r.name}: hesapta ${r.account}`),
    ...file.unknown.map((r) => `${r.number} ${r.name}: böyle bir hesap yok`),
  ]

  async function save() {
    setBusy(true)
    try {
      await send<Outcome>("POST", `${TERM}/kept`, { usernames: file!.found.map((s) => s.username), only })
      await refresh()
      toast.success(`${plural(file!.found.length, "öğrencinin")} dosyaları saklanacak`)
      onClose()
    } catch (e) {
      toast.error("Kaydedilemedi", { description: errorText(e) })
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{plural(file.found.length, "öğrencinin")} dosyaları saklansın</DialogTitle>
          <DialogDescription>
            {file.found
              .slice(0, 5)
              .map((s) => s.name)
              .join(", ")}
            {file.found.length > 5 ? ` ve ${file.found.length - 5} öğrenci daha` : ""}
          </DialogDescription>
        </DialogHeader>
        {skipped.length > 0 && (
          <Alert variant="destructive">
            <TriangleAlertIcon />
            <AlertTitle>{plural(skipped.length, "satır")} eşleşmedi, işaretlenmeyecek</AlertTitle>
            <AlertDescription>
              <ul className="max-h-40 overflow-auto">
                {skipped.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            </AlertDescription>
          </Alert>
        )}
        {before > 0 && (
          <Label className="font-normal">
            <Checkbox checked={only} onCheckedChange={(on) => setOnly(on === true)} /> Listede olmayanların işaretini kaldır
          </Label>
        )}
        <DialogFooter>
          <Button variant="outline" disabled={busy} onClick={onClose}>
            Vazgeç
          </Button>
          <Button disabled={busy || file.found.length === 0} onClick={() => void save()}>
            {busy && <Spinner />} Kaydet
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
