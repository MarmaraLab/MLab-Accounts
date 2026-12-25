"use client"

import { useEffect, useRef, useState, type FormEvent } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { DownloadIcon, EllipsisIcon, LinkIcon, PencilIcon, SchoolIcon, Trash2Icon, UploadIcon } from "lucide-react"

import { api, fileDownload, send, shareFile, type FileAccess, type SharedFile, type SharedFiles } from "@/lib/api"
import { ago, formatSize, formatTime } from "@/lib/format"
import { useMe } from "@/components/session"
import { SimpleSelect } from "@/components/simple-select"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Spinner } from "@/components/ui/spinner"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"

const ACCESS: { value: FileAccess; label: string }[] = [
  { value: "staff", label: "Personel" },
  { value: "admins", label: "Yöneticiler" },
  { value: "public", label: "Bağlantısı olan herkes" },
]
const DAYS = [
  { value: "1", label: "1 gün" },
  { value: "7", label: "7 gün" },
  { value: "30", label: "30 gün" },
  { value: "0", label: "Süresiz" },
]

const accessLabel = (access: FileAccess) => ACCESS.find((a) => a.value === access)?.label ?? access
const message = (e: unknown) => (e instanceof Error ? e.message : undefined)

async function copy(link: string) {
  try {
    await navigator.clipboard.writeText(link)
    toast.success("Bağlantı kopyalandı")
  } catch {
    toast.error("Kopyalanamadı", { description: link })
  }
}

async function download(file: SharedFile) {
  try {
    await api("/me") // signs in again first if the session has ended: a download can't
    window.location.assign(fileDownload(file.id))
  } catch (e) {
    toast.error("İndirilemedi", { description: message(e) })
  }
}

export function FilesView() {
  const admin = useMe().role === "admin"
  const { data, error, isLoading } = useSWR<SharedFiles>("/files")
  const [adding, setAdding] = useState(false)
  const [editing, setEditing] = useState<SharedFile | null>(null)
  const [removing, setRemoving] = useState<SharedFile | null>(null)
  // A link to a file that needs a sign-in opens this page with ?f=<id>.
  const [asked, setAsked] = useState(() => new URLSearchParams(window.location.search).get("f"))

  function closeAsked() {
    window.history.replaceState(null, "", window.location.pathname)
    setAsked(null)
  }

  return (
    <>
      <PageHeader
        title="Dosyalar"
        description={admin && data ? `${formatSize(data.used)} / ${formatSize(data.limit)}` : undefined}
      >
        {admin && (
          <Button disabled={!data} onClick={() => setAdding(true)}>
            <UploadIcon /> Dosya yükle
          </Button>
        )}
      </PageHeader>
      {error ? (
        <LoadError error={error} />
      ) : isLoading || !data ? (
        <TableSkeleton />
      ) : (
        <div className="rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Dosya</TableHead>
                {admin && <TableHead>Kimler</TableHead>}
                <TableHead>Eklendi</TableHead>
                <TableHead>Bitiş</TableHead>
                {admin && <TableHead>İndirme</TableHead>}
                <TableHead className="w-0" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.files.length === 0 && (
                <TableRow>
                  <TableCell colSpan={6} className="text-muted-foreground h-24 text-center">
                    Dosya yok.
                  </TableCell>
                </TableRow>
              )}
              {data.files.map((file) => (
                <TableRow key={file.id}>
                  <TableCell className="max-w-80">
                    <div className="truncate font-medium" title={file.name}>
                      {file.name}
                    </div>
                    <div className="text-muted-foreground text-xs tabular-nums">
                      {file.complete ? formatSize(file.size) : `yükleniyor, ${percent(file.received, file.size)}`}
                    </div>
                  </TableCell>
                  {admin && (
                    <TableCell>
                      <Badge variant={file.access === "public" ? "outline" : "secondary"}>{accessLabel(file.access)}</Badge>
                    </TableCell>
                  )}
                  <TableCell className="text-muted-foreground" title={`${formatTime(file.addedAt)}, ${file.by}`}>
                    {ago(file.addedAt)}
                  </TableCell>
                  <TableCell className="text-muted-foreground tabular-nums">
                    {file.expiresAt ? formatTime(file.expiresAt) : "süresiz"}
                  </TableCell>
                  {admin && <TableCell className="tabular-nums">{file.downloads}</TableCell>}
                  <TableCell>
                    <div className="flex justify-end gap-1">
                      <Button
                        variant="ghost"
                        size="icon-sm"
                        aria-label={`${file.name} indir`}
                        title="İndir"
                        disabled={!file.complete}
                        onClick={() => void download(file)}
                      >
                        <DownloadIcon />
                      </Button>
                      <FileMenu file={file} admin={admin} onEdit={() => setEditing(file)} onRemove={() => setRemoving(file)} />
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {adding && data && <UploadDialog piece={data.piece} onClose={() => setAdding(false)} />}
      {editing && <EditDialog file={editing} onClose={() => setEditing(null)} />}
      {removing && <RemoveDialog file={removing} onClose={() => setRemoving(null)} />}
      {asked && data && <AskedDialog file={data.files.find((f) => f.id === asked && f.complete)} onClose={closeAsked} />}
    </>
  )
}

const percent = (part: number, whole: number) => `%${Math.floor((part / whole) * 100)}`

function FileMenu(props: { file: SharedFile; admin: boolean; onEdit: () => void; onRemove: () => void }) {
  const { file, admin } = props
  return (
    <DropdownMenu>
      <DropdownMenuTrigger render={<Button size="icon-sm" variant="ghost" aria-label={`${file.name} işlemleri`} />}>
        <EllipsisIcon />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-56">
        {file.link && (
          <DropdownMenuItem disabled={!file.complete} onClick={() => void copy(file.link!)}>
            <LinkIcon /> Bağlantıyı kopyala
          </DropdownMenuItem>
        )}
        {file.schoolLink && (
          <DropdownMenuItem disabled={!file.complete} onClick={() => void copy(file.schoolLink!)}>
            <SchoolIcon /> Okul içi bağlantıyı kopyala
          </DropdownMenuItem>
        )}
        {admin && (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuItem disabled={!file.complete} onClick={props.onEdit}>
              <PencilIcon /> Düzenle
            </DropdownMenuItem>
            <DropdownMenuItem variant="destructive" onClick={props.onRemove}>
              <Trash2Icon /> Sil
            </DropdownMenuItem>
          </>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function Terms(props: {
  access: FileAccess
  days: string
  disabled: boolean
  onAccess: (access: FileAccess) => void
  onDays: (days: string) => void
}) {
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <div className="grid gap-2">
        <Label>Kimler</Label>
        <SimpleSelect
          className="w-full"
          label="Kimler"
          value={props.access}
          options={ACCESS}
          disabled={props.disabled}
          onChange={(value) => props.onAccess(value as FileAccess)}
        />
      </div>
      <div className="grid gap-2">
        <Label>Süre</Label>
        <SimpleSelect
          className="w-full"
          label="Süre"
          value={props.days}
          options={DAYS}
          disabled={props.disabled}
          onChange={props.onDays}
        />
      </div>
    </div>
  )
}

function UploadDialog({ piece, onClose }: { piece: number; onClose: () => void }) {
  const { mutate } = useSWRConfig()
  const [file, setFile] = useState<File | null>(null)
  const [access, setAccess] = useState<FileAccess>("staff")
  const [days, setDays] = useState("7")
  const [sent, setSent] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const stop = useRef<AbortController | null>(null)
  const busy = sent !== null

  useEffect(() => {
    // Leaving the page stops the upload.
    const leaving = (event: BeforeUnloadEvent) => stop.current && event.preventDefault()
    window.addEventListener("beforeunload", leaving)
    return () => {
      window.removeEventListener("beforeunload", leaving)
      stop.current?.abort()
    }
  }, [])

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (!file || busy) return
    const controller = new AbortController()
    stop.current = controller
    setSent(0)
    setError(null)
    try {
      const shared = await shareFile(file, access, Number(days) || null, piece, controller.signal, setSent)
      stop.current = null
      await mutate("/files")
      const link = shared.link ?? shared.schoolLink
      toast.success(`${shared.name} yüklendi`, link ? { action: { label: "Bağlantıyı kopyala", onClick: () => void copy(link) } } : undefined)
      onClose()
    } catch (e) {
      stop.current = null
      if (controller.signal.aborted) return void mutate("/files")
      setError(message(e) ?? "bir sorun oluştu")
      setSent(null)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="sm:max-w-md">
        <form onSubmit={(e) => void submit(e)} className="flex flex-col gap-4">
          <DialogHeader>
            <DialogTitle>Dosya yükle</DialogTitle>
          </DialogHeader>
          <div className="grid gap-2">
            <Label htmlFor="shared-file">Dosya</Label>
            <Input id="shared-file" type="file" disabled={busy} onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </div>
          <Terms access={access} days={days} disabled={busy} onAccess={setAccess} onDays={setDays} />
          {busy && file && (
            <div className="grid gap-1.5">
              <div
                role="progressbar"
                aria-label="Yükleme"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={Math.floor((sent / file.size) * 100)}
                className="bg-muted h-2 overflow-hidden rounded-full"
              >
                <div className="bg-primary h-full transition-[width]" style={{ width: `${(sent / file.size) * 100}%` }} />
              </div>
              <div className="text-muted-foreground text-xs tabular-nums">
                {formatSize(sent)} / {formatSize(file.size)}
              </div>
            </div>
          )}
          <p role="alert" className="text-destructive text-sm empty:hidden">
            {error}
          </p>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              {busy ? "Durdur" : "Vazgeç"}
            </Button>
            <Button type="submit" disabled={busy || !file}>
              {busy && <Spinner />} Yükle
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function EditDialog({ file, onClose }: { file: SharedFile; onClose: () => void }) {
  const { mutate } = useSWRConfig()
  const [access, setAccess] = useState(file.access)
  const [days, setDays] = useState(file.expiresAt ? "7" : "0")
  const [busy, setBusy] = useState(false)

  async function save(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    try {
      await send("PATCH", `/files/${file.id}`, { access, days: Number(days) || null })
      await mutate("/files")
      toast.success("Kaydedildi")
      onClose()
    } catch (e) {
      toast.error("Kaydedilemedi", { description: message(e) })
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="sm:max-w-md">
        <form onSubmit={(e) => void save(e)} className="flex flex-col gap-4">
          <DialogHeader>
            <DialogTitle className="break-all">{file.name}</DialogTitle>
          </DialogHeader>
          <Terms access={access} days={days} disabled={busy} onAccess={setAccess} onDays={setDays} />
          <DialogFooter>
            <Button type="button" variant="outline" disabled={busy} onClick={onClose}>
              Vazgeç
            </Button>
            <Button type="submit" disabled={busy}>
              {busy && <Spinner />} Kaydet
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function RemoveDialog({ file, onClose }: { file: SharedFile; onClose: () => void }) {
  const { mutate } = useSWRConfig()
  const [busy, setBusy] = useState(false)

  async function remove() {
    setBusy(true)
    try {
      await send("DELETE", `/files/${file.id}`)
      await mutate("/files")
      toast.success(`${file.name} silindi`)
      onClose()
    } catch (e) {
      toast.error("Silinemedi", { description: message(e) })
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="break-all">{file.name} silinsin mi?</DialogTitle>
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" disabled={busy} onClick={onClose}>
            Vazgeç
          </Button>
          <Button variant="destructive" disabled={busy} onClick={() => void remove()}>
            {busy && <Spinner />} Sil
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function AskedDialog({ file, onClose }: { file: SharedFile | undefined; onClose: () => void }) {
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="break-all">{file ? file.name : "Dosya yok"}</DialogTitle>
          <DialogDescription>{file ? formatSize(file.size) : "Silinmiş, süresi dolmuş ya da size açık değil."}</DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Kapat
          </Button>
          {file && (
            <Button onClick={() => void download(file)}>
              <DownloadIcon /> İndir
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
