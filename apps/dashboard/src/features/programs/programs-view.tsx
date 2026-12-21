"use client"

import { useState, type FormEvent } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { PlusIcon, Trash2Icon } from "lucide-react"

import { send, type Program } from "@/lib/api"
import { ago } from "@/lib/format"
import { useMe } from "@/components/session"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Spinner } from "@/components/ui/spinner"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"

/**
 * What "Program başlat" may start (ADR 0016): one list for the whole school, kept by admins. A room
 * action names an entry, never a command line, since Veyon runs it as the signed-in student.
 */
export function ProgramsView() {
  const me = useMe()
  const admin = me.role === "admin"
  const { mutate } = useSWRConfig()
  const { data, error, isLoading } = useSWR<{ programs: Program[] }>(admin ? "/programs" : null)
  const [adding, setAdding] = useState(false)
  const [removing, setRemoving] = useState<Program | null>(null)
  const programs = [...(data?.programs ?? [])].sort((a, b) => a.name.localeCompare(b.name, "tr"))

  async function remove(program: Program) {
    try {
      await send("DELETE", `/programs/${program.id}`)
      await mutate("/programs")
      toast.success(`${program.name} çıkarıldı`)
    } catch (e) {
      toast.error("Çıkarılamadı", { description: e instanceof Error ? e.message : undefined })
    }
    setRemoving(null)
  }

  if (!admin) return <PageHeader title="Programlar" />
  return (
    <>
      <PageHeader title="Programlar">
        <Button onClick={() => setAdding(true)}>
          <PlusIcon /> Program ekle
        </Button>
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
                <TableHead>Program</TableHead>
                <TableHead>Komut satırı</TableHead>
                <TableHead>Eklenme</TableHead>
                <TableHead className="w-0" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {programs.length === 0 && (
                <TableRow>
                  <TableCell colSpan={4} className="text-muted-foreground h-24 text-center">
                    Liste boş.
                  </TableCell>
                </TableRow>
              )}
              {programs.map((p) => (
                <TableRow key={p.id}>
                  <TableCell className="font-medium">{p.name}</TableCell>
                  <TableCell className="max-w-md truncate font-mono text-xs">{p.command}</TableCell>
                  <TableCell className="text-muted-foreground">{ago(p.addedAt)}</TableCell>
                  <TableCell>
                    <Button variant="ghost" size="icon-sm" aria-label={`${p.name} çıkar`} onClick={() => setRemoving(p)}>
                      <Trash2Icon />
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {adding && <AddProgramDialog onClose={() => setAdding(false)} />}
      <Dialog open={removing !== null} onOpenChange={(open) => !open && setRemoving(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{removing?.name} çıkarılsın mı?</DialogTitle>
          </DialogHeader>
          <DialogFooter>
            <DialogClose render={<Button variant="outline" />}>Vazgeç</DialogClose>
            <Button variant="destructive" onClick={() => removing && void remove(removing)}>
              Çıkar
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}

function AddProgramDialog({ onClose }: { onClose: () => void }) {
  const { mutate } = useSWRConfig()
  const [name, setName] = useState("")
  const [command, setCommand] = useState("")
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    try {
      const program = await send<Program>("POST", "/programs", { name: name.trim(), command: command.trim() })
      await mutate("/programs")
      toast.success(`${program.name} eklendi`)
      onClose()
    } catch (e) {
      toast.error("Eklenemedi", { description: e instanceof Error ? e.message : undefined })
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <form onSubmit={(e) => void submit(e)} className="grid gap-4">
          <DialogHeader>
            <DialogTitle>Program ekle</DialogTitle>
          </DialogHeader>
          <div className="grid gap-2">
            <Label htmlFor="program-name">Ad</Label>
            <Input id="program-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={64} autoFocus />
          </div>
          <div className="grid gap-2">
            <Label htmlFor="program-command">Komut satırı</Label>
            <Input
              id="program-command"
              value={command}
              onChange={(e) => setCommand(e.target.value)}
              maxLength={1000}
              placeholder={'"C:\\Program Files\\GeoGebra\\GeoGebra.exe"'}
              spellCheck={false}
              autoComplete="off"
              className="font-mono text-xs"
            />
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" disabled={busy} onClick={onClose}>
              Vazgeç
            </Button>
            <Button type="submit" disabled={busy || !name.trim() || !command.trim()}>
              {busy && <Spinner />} Ekle
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
