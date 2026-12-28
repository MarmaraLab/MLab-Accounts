"use client"

import { useState, type FormEvent } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { EllipsisIcon, KeyRoundIcon, MonitorCogIcon, PencilIcon, UserCheckIcon, UserPlusIcon, UserXIcon } from "lucide-react"

import { ACCOUNTS, send, type Outcome, type StaffMember, type StaffRole } from "@/lib/api"
import { formatTime } from "@/lib/format"
import { useMe } from "@/components/session"
import { PersonAvatar } from "@/components/person-avatar"
import { SimpleSelect } from "@/components/simple-select"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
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
import { Label } from "@/components/ui/label"
import { Spinner } from "@/components/ui/spinner"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { PlacesDialog } from "@/features/pcs/admins"
import { Confirm, PasswordsDialog, errorText } from "@/features/accounts/shared"

const ROLES = [
  { value: "teacher", label: "Öğretmen" },
  { value: "admin", label: "Yönetici" },
]

export function StaffView() {
  const me = useMe()
  const { mutate } = useSWRConfig()
  const { data, error, isLoading } = useSWR<{ staff: StaffMember[] }>(`${ACCOUNTS}/staff`)
  const { data: photos } = useSWR<{ photos: Record<string, string> }>("/photos")
  const [editing, setEditing] = useState<StaffMember | "new" | null>(null)
  const [resetting, setResetting] = useState<StaffMember | null>(null)
  const [placing, setPlacing] = useState<StaffMember | null>(null)
  const [disabling, setDisabling] = useState<StaffMember | null>(null)
  const [outcome, setOutcome] = useState<Outcome | null>(null)

  const refresh = () => mutate((key) => typeof key === "string" && key.startsWith(ACCOUNTS))

  async function change(member: StaffMember, body: Record<string, unknown>, done: string) {
    try {
      await send("PATCH", `${ACCOUNTS}/staff/${member.username}`, body)
      await refresh()
      toast.success(done)
    } catch (e) {
      toast.error("Değiştirilemedi", { description: errorText(e) })
    }
  }

  return (
    <>
      <PageHeader title="Personel">
        <Button onClick={() => setEditing("new")}>
          <UserPlusIcon /> Personel ekle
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
                <TableHead>Ad Soyad</TableHead>
                <TableHead>Kullanıcı adı</TableHead>
                <TableHead>Görev</TableHead>
                <TableHead>Durum</TableHead>
                <TableHead>Eklenme</TableHead>
                <TableHead className="w-0" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.staff.length === 0 && (
                <TableRow>
                  <TableCell colSpan={6} className="text-muted-foreground h-24 text-center">
                    Henüz personel hesabı yok.
                  </TableCell>
                </TableRow>
              )}
              {data.staff.map((m) => {
                const self = m.username.toLowerCase() === me.account.toLowerCase()
                const active = m.status === "active"
                return (
                  <TableRow key={m.username} className={active ? undefined : "text-muted-foreground"}>
                    <TableCell className="font-medium">
                      <span className="flex items-center gap-2">
                        <PersonAvatar account={m.username} name={m.name} photo={photos?.photos[m.username.toLowerCase()]} />
                        {m.name}
                      </span>
                    </TableCell>
                    <TableCell className="font-mono">{m.username}</TableCell>
                    <TableCell>
                      <div className="flex flex-wrap gap-1">
                        <Badge variant="secondary">{m.role === "admin" ? "Yönetici" : "Öğretmen"}</Badge>
                        {m.accounts && <Badge variant="outline">Hesap yöneticisi</Badge>}
                      </div>
                    </TableCell>
                    <TableCell>{active ? "aktif" : `devre dışı ${m.leftOn ?? ""}`}</TableCell>
                    <TableCell className="text-muted-foreground tabular-nums">{formatTime(m.createdAt)}</TableCell>
                    <TableCell>
                      <DropdownMenu>
                        <DropdownMenuTrigger render={<Button size="icon-sm" variant="ghost" aria-label="İşlemler" />}>
                          <EllipsisIcon />
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end" className="min-w-48">
                          <DropdownMenuItem onClick={() => setEditing(m)}>
                            <PencilIcon /> Düzenle
                          </DropdownMenuItem>
                          <DropdownMenuItem disabled={!active} onClick={() => setResetting(m)}>
                            <KeyRoundIcon /> Şifre sıfırla
                          </DropdownMenuItem>
                          {me.role === "admin" && (
                            <DropdownMenuItem onClick={() => setPlacing(m)}>
                              <MonitorCogIcon /> Bilgisayar yöneticiliği
                            </DropdownMenuItem>
                          )}
                          <DropdownMenuSeparator />
                          {active ? (
                            <DropdownMenuItem variant="destructive" disabled={self} onClick={() => setDisabling(m)}>
                              <UserXIcon /> Devre dışı bırak
                            </DropdownMenuItem>
                          ) : (
                            <DropdownMenuItem onClick={() => void change(m, { active: true }, "Yeniden etkinleştirildi")}>
                              <UserCheckIcon /> Yeniden etkinleştir
                            </DropdownMenuItem>
                          )}
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        </div>
      )}
      <StaffDialog
        member={editing}
        self={editing !== null && editing !== "new" && editing.username.toLowerCase() === me.account.toLowerCase()}
        onClose={() => setEditing(null)}
        onSaved={async (out) => {
          await refresh()
          if (out) setOutcome(out)
          else toast.success("Kaydedildi")
        }}
      />
      {placing && <PlacesDialog account={placing.username} name={placing.name} onClose={() => setPlacing(null)} />}
      <Confirm
        open={resetting !== null}
        onOpenChange={(open) => !open && setResetting(null)}
        title={`${resetting?.name ?? ""} için yeni şifre?`}
        description="Eski şifre hemen geçersiz olur."
        action="Şifreyi sıfırla"
        onConfirm={async () => {
          try {
            setOutcome(await send<Outcome>("POST", `${ACCOUNTS}/staff/${resetting!.username}/reset`))
            await refresh()
          } catch (e) {
            toast.error("Sıfırlanamadı", { description: errorText(e) })
          }
        }}
      />
      <Confirm
        open={disabling !== null}
        onOpenChange={(open) => !open && setDisabling(null)}
        title={`${disabling?.name ?? ""} devre dışı bırakılsın mı?`}
        description="Giriş yapamaz. Dosyaları ve grupları saklanır."
        action="Devre dışı bırak"
        destructive
        onConfirm={() => change(disabling!, { active: false }, "Devre dışı bırakıldı")}
      />
      <PasswordsDialog outcome={outcome} title="Şifre" onClose={() => setOutcome(null)} />
    </>
  )
}

function StaffDialog({
  member,
  self,
  onClose,
  onSaved,
}: {
  member: StaffMember | "new" | null
  self: boolean
  onClose: () => void
  onSaved: (out: Outcome | null) => Promise<void>
}) {
  return (
    <Dialog open={member !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        {member !== null && (
          <StaffForm
            key={member === "new" ? "new" : member.username}
            member={member === "new" ? null : member}
            self={self}
            onClose={onClose}
            onSaved={onSaved}
          />
        )}
      </DialogContent>
    </Dialog>
  )
}

function StaffForm({
  member,
  self,
  onClose,
  onSaved,
}: {
  member: StaffMember | null
  self: boolean
  onClose: () => void
  onSaved: (out: Outcome | null) => Promise<void>
}) {
  const [given, setGiven] = useState(member?.given ?? "")
  const [surname, setSurname] = useState(member?.surname ?? "")
  const [role, setRole] = useState<StaffRole>(member?.role ?? "teacher")
  const [accounts, setAccounts] = useState(member?.accounts ?? false)
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    try {
      if (member) {
        const body: Record<string, unknown> = {}
        if (given !== member.given) body.given = given
        if (surname !== member.surname) body.surname = surname
        if (role !== member.role) body.role = role
        if (accounts !== member.accounts) body.accounts = accounts
        if (Object.keys(body).length) await send("PATCH", `${ACCOUNTS}/staff/${member.username}`, body)
        onClose()
        await onSaved(null)
      } else {
        const out = await send<Outcome>("POST", `${ACCOUNTS}/staff`, { given, surname, role, accounts })
        onClose()
        await onSaved(out)
      }
    } catch (err) {
      toast.error(member ? "Kaydedilemedi" : "Eklenemedi", { description: errorText(err) })
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="grid gap-4">
      <DialogHeader>
        <DialogTitle>{member ? member.name : "Personel ekle"}</DialogTitle>
        {!member && <DialogDescription>Kullanıcı adı: Ayşe Nur Kaya → ayse.kaya</DialogDescription>}
      </DialogHeader>
      <div className="grid grid-cols-2 gap-2">
        <div className="grid gap-1.5">
          <Label htmlFor="staff-given">Ad</Label>
          <Input id="staff-given" autoFocus value={given} onChange={(e) => setGiven(e.target.value)} />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="staff-surname">Soyad</Label>
          <Input id="staff-surname" value={surname} onChange={(e) => setSurname(e.target.value)} />
        </div>
      </div>
      <div className="grid gap-1.5">
        <Label>Görev</Label>
        <SimpleSelect value={role} onChange={(v) => setRole(v as StaffRole)} options={ROLES} label="Görev" />
      </div>
      <Label className="flex items-start gap-2 font-normal">
        <Checkbox
          checked={accounts}
          disabled={self && accounts}
          onCheckedChange={(on) => setAccounts(on === true)}
          className="mt-0.5"
        />
        <span>
          Hesap yöneticisi
          {self && accounts && <span className="text-muted-foreground"> (kendinizden kaldıramazsınız)</span>}
        </span>
      </Label>
      <DialogFooter>
        <Button type="button" variant="outline" disabled={busy} onClick={onClose}>
          Vazgeç
        </Button>
        <Button type="submit" disabled={busy || !given.trim() || !surname.trim()}>
          {busy && <Spinner />} {member ? "Kaydet" : "Ekle"}
        </Button>
      </DialogFooter>
    </form>
  )
}
