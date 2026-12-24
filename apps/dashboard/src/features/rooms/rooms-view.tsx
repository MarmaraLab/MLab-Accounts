"use client"

import { useState, type FormEvent } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { KeyRoundIcon, PencilIcon, PlusIcon, Trash2Icon } from "lucide-react"

import { send, type Person, type Room } from "@/lib/api"
import { useMe } from "@/components/session"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Spinner } from "@/components/ui/spinner"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { OfflineCodeDialog } from "./offline-code"

/** Room names go into key and file names on the PCs: "Bilgisayar Lab 1" becomes bilgisayar-lab-1 while typing. */
function roomName(text: string): string {
  const ascii: Record<string, string> = { ç: "c", ğ: "g", ı: "i", ö: "o", ş: "s", ü: "u" }
  return text
    .toLocaleLowerCase("tr")
    .replace(/[çğıöşü]/g, (letter) => ascii[letter])
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-/, "")
    .slice(0, 32)
}

export function RoomsView() {
  const me = useMe()
  const admin = me.role === "admin"
  const { data, error, isLoading } = useSWR<{ rooms: Room[] }>("/rooms")
  const [editing, setEditing] = useState<Room | null>(null)
  const [code, setCode] = useState<string | null>(null)
  const [adding, setAdding] = useState(false)
  const [removing, setRemoving] = useState<Room | null>(null)

  return (
    <>
      <PageHeader
        title="Derslikler"
        description={
          admin
            ? undefined
            : "Değişiklik için yöneticiye başvurun."
        }
      >
        {admin && (
          <Button onClick={() => setAdding(true)}>
            <PlusIcon /> Derslik ekle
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
                <TableHead>Derslik</TableHead>
                <TableHead>Bilgisayar</TableHead>
                <TableHead>Öğretmenler</TableHead>
                <TableHead className="w-0" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.rooms.length === 0 && (
                <TableRow>
                  <TableCell colSpan={4} className="text-muted-foreground h-24 text-center">
                    {admin ? "Derslik yok." : "Size verilmiş derslik yok."}
                  </TableCell>
                </TableRow>
              )}
              {data.rooms.map((room) => (
                <TableRow key={room.name}>
                  <TableCell className="font-medium">{room.name}</TableCell>
                  <TableCell className="tabular-nums">{room.pcs}</TableCell>
                  <TableCell>
                    <div className="flex flex-wrap gap-1">
                      {room.teachers.length ? (
                        room.teachers.map((t) => (
                          <Badge key={t} variant="secondary">
                            {t}
                          </Badge>
                        ))
                      ) : (
                        <span className="text-muted-foreground">yok</span>
                      )}
                    </div>
                  </TableCell>
                  <TableCell>
                    <div className="flex justify-end gap-1">
                      <Button variant="ghost" size="icon-sm" aria-label={`${room.name} kodu`} title="Derslik kodu" onClick={() => setCode(room.name)}>
                        <KeyRoundIcon />
                      </Button>
                      {admin && (
                        <>
                          <Button variant="ghost" size="icon-sm" aria-label={`${room.name} öğretmenleri`} title="Öğretmenler" onClick={() => setEditing(room)}>
                            <PencilIcon />
                          </Button>
                          <Button variant="ghost" size="icon-sm" aria-label={`${room.name} dersliğini sil`} title="Sil" onClick={() => setRemoving(room)}>
                            <Trash2Icon />
                          </Button>
                        </>
                      )}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {admin && editing && <TeachersDialog room={editing} onClose={() => setEditing(null)} />}
      {admin && adding && <AddRoomDialog onClose={() => setAdding(false)} />}
      {admin && removing && <RemoveRoomDialog room={removing} onClose={() => setRemoving(null)} />}
      {code && data && (
        <OfflineCodeDialog rooms={data.rooms.map((r) => r.name)} room={code} onClose={() => setCode(null)} />
      )}
    </>
  )
}

/** A room is in /me too: the other pages' room lists come from there. */
function useRefreshRooms() {
  const { mutate } = useSWRConfig()
  return () => Promise.all(["/rooms", "/me", "/pcs"].map((key) => mutate(key)))
}

function AddRoomDialog({ onClose }: { onClose: () => void }) {
  const refresh = useRefreshRooms()
  const [name, setName] = useState("")
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const room = await send<Room>("POST", "/rooms", { name: name.replace(/-$/, "") })
      await refresh()
      toast.success(`${room.name} eklendi`)
      onClose()
    } catch (e) {
      setError(e instanceof Error ? e.message : "bir sorun oluştu")
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="sm:max-w-sm">
        <form onSubmit={(e) => void submit(e)} className="flex flex-col gap-4">
          <DialogHeader>
            <DialogTitle>Derslik ekle</DialogTitle>
          </DialogHeader>
          <div className="grid gap-2">
            <Label htmlFor="room-name">Ad</Label>
            <Input
              id="room-name"
              value={name}
              onChange={(e) => setName(roomName(e.target.value))}
              placeholder="lab-1"
              autoComplete="off"
              spellCheck={false}
              autoFocus
            />
            <p role="alert" className="text-destructive text-sm empty:hidden">
              {error}
            </p>
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" disabled={busy} onClick={onClose}>
              Vazgeç
            </Button>
            <Button type="submit" disabled={busy || !name}>
              {busy && <Spinner />} Ekle
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function RemoveRoomDialog({ room, onClose }: { room: Room; onClose: () => void }) {
  const refresh = useRefreshRooms()
  const [busy, setBusy] = useState(false)

  async function remove() {
    setBusy(true)
    try {
      await send("DELETE", `/rooms/${encodeURIComponent(room.name)}`)
      await refresh()
      toast.success(`${room.name} silindi`)
      onClose()
    } catch (e) {
      toast.error("Silinemedi", { description: e instanceof Error ? e.message : undefined })
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !busy && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{room.name} silinsin mi?</DialogTitle>
          {room.pcs > 0 && (
            <DialogDescription>{room.pcs} bilgisayar dersliksiz kalır ve derslik kodu onlarda çalışmaz.</DialogDescription>
          )}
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

function TeachersDialog({ room, onClose }: { room: Room; onClose: () => void }) {
  const { mutate } = useSWRConfig()
  const { data, error } = useSWR<{ staff: Person[] }>("/staff")
  const [chosen, setChosen] = useState(() => new Set(room.teachers.map((t) => t.toLocaleLowerCase("tr"))))
  const [busy, setBusy] = useState(false)

  // Teachers given the room who are no longer in the staff groups still show, so they can be taken off.
  const people: Person[] = [
    ...(data?.staff ?? []),
    ...room.teachers
      .filter((t) => !data?.staff.some((p) => p.account.toLocaleLowerCase("tr") === t.toLocaleLowerCase("tr")))
      .map((t) => ({ account: t, name: `${t} (personel grubunda değil)`, role: "teacher" as const })),
  ]

  function toggle(account: string, on: boolean) {
    const next = new Set(chosen)
    const key = account.toLocaleLowerCase("tr")
    if (on) next.add(key)
    else next.delete(key)
    setChosen(next)
  }

  async function save() {
    setBusy(true)
    try {
      const teachers = people.filter((p) => chosen.has(p.account.toLocaleLowerCase("tr"))).map((p) => p.account)
      await send("PUT", `/rooms/${encodeURIComponent(room.name)}/teachers`, { teachers })
      await mutate("/rooms")
      toast.success(`${room.name} öğretmenleri kaydedildi`)
      onClose()
    } catch (e) {
      toast.error("Kaydedilemedi", { description: e instanceof Error ? e.message : undefined })
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{room.name} öğretmenleri</DialogTitle>
        </DialogHeader>
        {error ? (
          <LoadError error={error} />
        ) : (
          <ScrollArea className="max-h-80">
            <ul className="flex flex-col gap-1 pr-3">
              {people.map((p) => (
                <li key={p.account}>
                  <label className="hover:bg-muted flex items-center gap-3 rounded-md px-2 py-1.5 text-sm">
                    <Checkbox
                      checked={chosen.has(p.account.toLocaleLowerCase("tr"))}
                      onCheckedChange={(on) => toggle(p.account, on === true)}
                    />
                    <span className="flex-1">
                      {p.name} <span className="text-muted-foreground">· {p.account}</span>
                    </span>
                    {p.role === "admin" && <Badge variant="outline">yönetici</Badge>}
                  </label>
                </li>
              ))}
              {data && people.length === 0 && (
                <li className="text-muted-foreground text-sm">Öğretmen veya yönetici grubunda kimse yok.</li>
              )}
            </ul>
          </ScrollArea>
        )}
        <DialogFooter>
          <DialogClose render={<Button variant="outline" />}>Vazgeç</DialogClose>
          <Button onClick={save} disabled={busy || !data}>
            Kaydet
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
