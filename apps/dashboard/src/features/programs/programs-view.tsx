"use client"

import { useState, type FormEvent } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { PlusIcon, SearchIcon, Trash2Icon } from "lucide-react"

import { send, type FoundProgram, type Program } from "@/lib/api"
import { ago, fold } from "@/lib/format"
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
import { ScrollArea } from "@/components/ui/scroll-area"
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
      {adding && <AddProgramDialog programs={programs} onClose={() => setAdding(false)} />}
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

/** The programs PCs have in their Start menus, to pick from; a command line by hand for the rest. */
function AddProgramDialog({ programs, onClose }: { programs: Program[]; onClose: () => void }) {
  const { mutate } = useSWRConfig()
  const { data, error, isLoading } = useSWR<{ programs: FoundProgram[] }>("/programs/found")
  const [query, setQuery] = useState("")
  const [byHand, setByHand] = useState(false)
  const [name, setName] = useState("")
  const [command, setCommand] = useState("")
  const [busy, setBusy] = useState<string | null>(null)

  const q = fold(query.trim())
  const found = (data?.programs ?? [])
    .filter((p) => !q || fold(p.name).includes(q) || fold(p.command).includes(q))
    .sort((a, b) => a.name.localeCompare(b.name, "tr"))

  async function add(name: string, command: string) {
    setBusy(command)
    try {
      const program = await send<Program>("POST", "/programs", { name, command })
      await Promise.all([mutate("/programs"), mutate("/programs/found")])
      toast.success(`${program.name} eklendi`)
      return true
    } catch (e) {
      toast.error("Eklenemedi", { description: e instanceof Error ? e.message : undefined })
      return false
    } finally {
      setBusy(null)
    }
  }

  function pick(p: FoundProgram) {
    // Names are unique in the list: another program with this one's name needs its own.
    const taken = programs.some((x) => x.name.toLocaleLowerCase("tr") === p.name.toLocaleLowerCase("tr"))
    if (!taken) return void add(p.name, p.command)
    setName(p.name)
    setCommand(p.command)
    setByHand(true)
  }

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (await add(name.trim(), command.trim())) onClose()
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Program ekle</DialogTitle>
        </DialogHeader>
        {byHand ? (
          <form onSubmit={(e) => void submit(e)} className="grid gap-4">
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
              <Button type="button" variant="outline" disabled={busy !== null} onClick={() => setByHand(false)}>
                Geri
              </Button>
              <Button type="submit" disabled={busy !== null || !name.trim() || !command.trim()}>
                {busy !== null && <Spinner />} Ekle
              </Button>
            </DialogFooter>
          </form>
        ) : (
          <>
            <div className="relative min-w-0">
              <SearchIcon className="text-muted-foreground absolute top-1/2 left-2.5 size-4 -translate-y-1/2" />
              <Input
                autoFocus
                placeholder="Bilgisayarlardaki programlarda ara"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                className="pl-8"
                aria-label="Bilgisayarlardaki programlarda ara"
              />
            </div>
            <ScrollArea className="h-80 min-w-0">
              {error ? (
                <LoadError error={error} />
              ) : isLoading || !data ? (
                <TableSkeleton rows={6} />
              ) : found.length === 0 ? (
                <p className="text-muted-foreground p-2 text-sm">Sonuç yok.</p>
              ) : (
                <ul className="divide-y pr-3 text-sm">
                  {found.map((p) => (
                    <li key={p.command} className="flex items-center gap-3 py-2">
                      <div className="min-w-0 flex-1">
                        <div className="truncate font-medium">{p.name}</div>
                        <div className="text-muted-foreground truncate text-xs" title={p.command}>
                          {p.pcs} bilgisayar · {p.command}
                        </div>
                      </div>
                      <Button
                        size="sm"
                        variant="outline"
                        disabled={busy !== null}
                        aria-label={`${p.name} ekle`}
                        onClick={() => pick(p)}
                      >
                        {busy === p.command ? <Spinner /> : <PlusIcon />} Ekle
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
            </ScrollArea>
            <DialogFooter>
              <Button
                variant="outline"
                onClick={() => {
                  setName("")
                  setCommand("")
                  setByHand(true)
                }}
              >
                Elle ekle
              </Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
