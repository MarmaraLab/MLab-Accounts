"use client"

import { useState } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { PlusIcon, XIcon } from "lucide-react"

import { send, type Pc, type PcAdmin, type Person } from "@/lib/api"
import { useMe } from "@/components/session"
import { LoadError, TableSkeleton } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Dialog, DialogClose, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Spinner } from "@/components/ui/spinner"
import { NeedsCode } from "@/features/account/needs-code"

const PATH = "/pc-admins"
const same = (a: string, b: string) => a.toLowerCase() === b.toLowerCase()
const nowhere = (account: string): PcAdmin => ({ account, all: false, rooms: [], pcs: [] })

function useSave() {
  const { mutate } = useSWRConfig()
  return async (next: PcAdmin) => {
    try {
      await send("PUT", `${PATH}/${encodeURIComponent(next.account)}`, { all: next.all, rooms: next.rooms, pcs: next.pcs })
      await mutate(PATH)
      toast.success("Kaydedildi")
      return true
    } catch (e) {
      toast.error("Kaydedilemedi", { description: e instanceof Error ? e.message : undefined })
      return false
    }
  }
}

/** One PC's Windows administrators (ADR 0034). Those from the room or from everywhere are changed at the person. */
export function PcAdmins({ pc }: { pc: Pc }) {
  const me = useMe()
  const save = useSave()
  const { data, error } = useSWR<{ admins: PcAdmin[] }>(PATH)
  const { data: people } = useSWR<{ staff: Person[] }>("/staff")
  const [busy, setBusy] = useState(false)
  const [asking, setAsking] = useState(false)

  if (error) return <LoadError error={error} />
  const here = (data?.admins ?? []).filter((a) => a.all || a.pcs.includes(pc.name) || (pc.room !== null && a.rooms.includes(pc.room)))
  const others = (people?.staff ?? []).filter((p) => !here.some((a) => same(a.account, p.account)))
  const name = (account: string) => people?.staff.find((p) => same(p.account, account))?.name ?? account

  async function change(account: string, on: boolean) {
    if (!me.strong) return setAsking(true)
    const mine = data?.admins.find((a) => same(a.account, account)) ?? nowhere(account)
    setBusy(true)
    await save({ ...mine, pcs: on ? [...mine.pcs, pc.name] : mine.pcs.filter((p) => p !== pc.name) })
    setBusy(false)
  }

  return (
    <div className="grid gap-1.5 text-sm">
      <span className="text-muted-foreground">Windows yöneticileri</span>
      <div className="flex flex-wrap items-center gap-1.5">
        {here.map((a) => {
          const from = a.all ? "tüm bilgisayarlar" : pc.room !== null && a.rooms.includes(pc.room) ? pc.room : null
          const waiting = !pc.admins.some((p) => same(p, a.account))
          return (
            <Badge key={a.account} variant={waiting ? "outline" : "secondary"}>
              {name(a.account)}
              {from && ` · ${from}`}
              {waiting && " · bekliyor"}
              {!from && (
                <button type="button" disabled={busy} aria-label={`${name(a.account)}: çıkar`} onClick={() => void change(a.account, false)}>
                  <XIcon className="size-3" />
                </button>
              )}
            </Badge>
          )
        })}
        <DropdownMenu>
          <DropdownMenuTrigger render={<Button size="xs" variant="outline" disabled={busy || !data || others.length === 0} />}>
            <PlusIcon /> Ekle
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="max-h-72 min-w-56">
            {others.map((p) => (
              <DropdownMenuItem key={p.account} onClick={() => void change(p.account, true)}>
                {p.name} <span className="text-muted-foreground">· {p.account}</span>
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      <Dialog open={asking} onOpenChange={setAsking}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Windows yöneticileri</DialogTitle>
          </DialogHeader>
          <NeedsCode onDone={() => setAsking(false)} />
        </DialogContent>
      </Dialog>
    </div>
  )
}

/** Where one person is a Windows administrator (ADR 0034). */
export function PlacesDialog({ account, name, onClose }: { account: string; name: string; onClose: () => void }) {
  const me = useMe()
  const { data, error } = useSWR<{ admins: PcAdmin[] }>(me.strong ? PATH : null)
  const { data: pcs } = useSWR<{ pcs: Pc[] }>("/pcs")
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{name}: bilgisayar yöneticiliği</DialogTitle>
        </DialogHeader>
        {!me.strong ? (
          <NeedsCode />
        ) : error ? (
          <LoadError error={error} />
        ) : !data || !pcs ? (
          <TableSkeleton rows={4} />
        ) : (
          <Places start={data.admins.find((a) => same(a.account, account)) ?? nowhere(account)} rooms={me.rooms} pcs={pcs.pcs} onClose={onClose} />
        )}
      </DialogContent>
    </Dialog>
  )
}

function Places({ start, rooms, pcs, onClose }: { start: PcAdmin; rooms: string[]; pcs: Pc[]; onClose: () => void }) {
  const save = useSave()
  const [now, setNow] = useState(start)
  const [busy, setBusy] = useState(false)
  const toggled = (list: string[], item: string, on: boolean) => (on ? [...list, item] : list.filter((i) => i !== item))
  const groups = [...rooms, null].map((room) => ({ room, pcs: pcs.filter((pc) => pc.room === room) }))

  async function submit() {
    setBusy(true)
    if (await save(now)) onClose()
    else setBusy(false)
  }

  return (
    <>
      <ScrollArea className="max-h-96">
        <div className="flex flex-col gap-1 pr-3 text-sm">
          <Choice label="Tüm bilgisayarlar" checked={now.all} onChange={(all) => setNow({ ...now, all })} />
          {groups.map(({ room, pcs }) => (
            <div key={room ?? ""}>
              {room !== null ? (
                <Choice
                  label={`${room}: tümü`}
                  checked={now.all || now.rooms.includes(room)}
                  disabled={now.all}
                  onChange={(on) => setNow({ ...now, rooms: toggled(now.rooms, room, on) })}
                />
              ) : (
                pcs.length > 0 && <div className="text-muted-foreground px-2 py-1.5">Dersliksiz</div>
              )}
              <div className="pl-6">
                {pcs.map((pc) => {
                  const covered = now.all || (room !== null && now.rooms.includes(room))
                  return (
                    <Choice
                      key={pc.name}
                      label={pc.name}
                      note={pc.role === "teacher" ? "öğretmen" : pc.role === "general" ? "genel" : undefined}
                      checked={covered || now.pcs.includes(pc.name)}
                      disabled={covered}
                      onChange={(on) => setNow({ ...now, pcs: toggled(now.pcs, pc.name, on) })}
                    />
                  )
                })}
              </div>
            </div>
          ))}
        </div>
      </ScrollArea>
      <DialogFooter>
        <DialogClose render={<Button variant="outline" disabled={busy} />}>Vazgeç</DialogClose>
        <Button onClick={() => void submit()} disabled={busy}>
          {busy && <Spinner />} Kaydet
        </Button>
      </DialogFooter>
    </>
  )
}

function Choice({ label, note, checked, disabled, onChange }: {
  label: string
  note?: string
  checked: boolean
  disabled?: boolean
  onChange: (on: boolean) => void
}) {
  return (
    <label className="hover:bg-muted flex items-center gap-3 rounded-md px-2 py-1.5">
      <Checkbox checked={checked} disabled={disabled} onCheckedChange={(on) => onChange(on === true)} />
      <span className="flex-1">{label}</span>
      {note && <Badge variant="outline">{note}</Badge>}
    </label>
  )
}
