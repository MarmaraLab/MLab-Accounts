"use client"

import { useState, type FormEvent } from "react"
import useSWR from "swr"
import { toast } from "sonner"
import { EllipsisIcon, LogOutIcon, ShieldOffIcon } from "lucide-react"

import { ACCOUNTS, send, type Homes, type MasterAccount, type MasterAccounts } from "@/lib/api"
import { PasswordInput } from "@/components/password-input"
import { useMe } from "@/components/session"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Spinner } from "@/components/ui/spinner"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { NeedsCode } from "@/features/account/needs-code"
import { Confirm } from "@/features/accounts/shared"

const REQUIRED = { off: "Kod isteğe bağlı", admins: "Kod yöneticilere zorunlu", everyone: "Kod herkese zorunlu" }

const errorText = (e: unknown) => (e instanceof Error ? e.message : undefined)

/** What else takes a shell on the server, for those who are both kinds of admin (ADR 0026). */
export function MasterView() {
  const me = useMe()
  const { data, error, mutate } = useSWR<MasterAccounts>("/master/accounts")
  const [taking, setTaking] = useState<MasterAccount | null>(null)
  const [ending, setEnding] = useState<MasterAccount | null>(null)

  return (
    <>
      <PageHeader title="Sunucu işlemleri">
        {data && <Badge variant="secondary">{REQUIRED[data.secondFactorFor]}</Badge>}
      </PageHeader>
      {error ? (
        <LoadError error={error} />
      ) : !data ? (
        <TableSkeleton />
      ) : (
        <div className="rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Ad Soyad</TableHead>
                <TableHead>Kullanıcı adı</TableHead>
                <TableHead>Görev</TableHead>
                <TableHead>Doğrulama kodu</TableHead>
                <TableHead>Açık oturum</TableHead>
                <TableHead className="w-0" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.accounts.map((a) => {
                const self = a.account.toLowerCase() === me.account.toLowerCase()
                return (
                  <TableRow key={a.account}>
                    <TableCell className="font-medium">{a.name}</TableCell>
                    <TableCell className="font-mono">{a.account}</TableCell>
                    <TableCell>
                      <div className="flex flex-wrap gap-1">
                        {a.role && <Badge variant="secondary">{a.role === "admin" ? "Yönetici" : "Öğretmen"}</Badge>}
                        {a.accounts && <Badge variant="outline">Hesap yöneticisi</Badge>}
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className="flex flex-wrap gap-1">
                        <Badge variant={a.secondFactor ? "default" : "secondary"}>{a.secondFactor ? "Açık" : "Kapalı"}</Badge>
                        {a.passkey && <Badge variant="outline">Geçiş anahtarı</Badge>}
                      </div>
                    </TableCell>
                    <TableCell className="tabular-nums">{a.sessions}</TableCell>
                    <TableCell>
                      <DropdownMenu>
                        <DropdownMenuTrigger render={<Button size="icon-sm" variant="ghost" aria-label="İşlemler" />}>
                          <EllipsisIcon />
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end" className="min-w-52">
                          <DropdownMenuItem disabled={self || !(a.secondFactor || a.passkey)} onClick={() => setTaking(a)}>
                            <ShieldOffIcon /> Doğrulama kodunu kapat
                          </DropdownMenuItem>
                          <DropdownMenuItem disabled={a.sessions <= (self ? 1 : 0)} onClick={() => setEnding(a)}>
                            <LogOutIcon /> {self ? "Diğer oturumları kapat" : "Oturumları kapat"}
                          </DropdownMenuItem>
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
      {me.accounts.on && <HomesCard />}
      <Dialog open={taking !== null} onOpenChange={(open) => !open && setTaking(null)}>
        <DialogContent className="sm:max-w-sm">
          {taking && !me.strong && (
            <>
              <DialogHeader>
                <DialogTitle>{taking.name} için doğrulama kodunu kapat</DialogTitle>
              </DialogHeader>
              <NeedsCode />
            </>
          )}
          {taking && me.strong && <TakeOff member={taking} onClose={() => setTaking(null)} onDone={() => void mutate()} />}
        </DialogContent>
      </Dialog>
      <Confirm
        open={ending !== null}
        onOpenChange={(open) => !open && setEnding(null)}
        title={`${ending?.name ?? ""} için oturumlar kapatılsın mı?`}
        description="Panele yeniden giriş yapması gerekir."
        action="Kapat"
        onConfirm={async () => {
          try {
            await send("DELETE", `/master/accounts/${encodeURIComponent(ending!.account)}/sessions`)
            toast.success("Oturumlar kapatıldı")
          } catch (e) {
            toast.error("Kapatılamadı", { description: errorText(e) })
          }
          await mutate()
        }}
      />
    </>
  )
}

/** For a lost phone. The admin's own password: a page left open isn't enough. */
function TakeOff({ member, onClose, onDone }: { member: MasterAccount; onClose: () => void; onDone: () => void }) {
  const [password, setPassword] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await send("DELETE", `/master/accounts/${encodeURIComponent(member.account)}/second-factor`, { password })
      toast.success("Doğrulama kodu kapatıldı")
      onDone()
      onClose()
    } catch (e) {
      const text = errorText(e) ?? "bir sorun oluştu"
      setError(text.charAt(0).toLocaleUpperCase("tr") + text.slice(1) + ".")
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="flex min-w-0 flex-col gap-4">
      <DialogHeader>
        <DialogTitle>{member.name} için doğrulama kodunu kapat</DialogTitle>
      </DialogHeader>
      <p className="text-muted-foreground text-sm">Geçiş anahtarları da silinir; yalnızca şifresiyle girebilir. Kendisinin istediğinden emin olun.</p>
      <div className="grid gap-2">
        <Label htmlFor="master-password">Kendi şifreniz</Label>
        <PasswordInput
          id="master-password"
          autoComplete="current-password"
          autoFocus
          required
          maxLength={128}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </div>
      <p role="alert" className="text-destructive text-sm empty:hidden">
        {error}
      </p>
      <DialogFooter>
        <Button type="button" variant="outline" disabled={busy} onClick={onClose}>
          Vazgeç
        </Button>
        <Button type="submit" variant="destructive" disabled={busy}>
          {busy && <Spinner />} Kapat
        </Button>
      </DialogFooter>
    </form>
  )
}

/** Folders, rights and quotas as account creation makes them: after a restore, or when one is wrong. */
function HomesCard() {
  const { data, error } = useSWR<Homes>(`${ACCOUNTS}/homes`)
  const [username, setUsername] = useState("")
  const [asking, setAsking] = useState(false)
  const [done, setDone] = useState<number | null>(null)
  const one = username.trim().toLowerCase()
  const all = data ? [...data.students, ...data.staff] : []

  async function repair() {
    const wanted = one ? [one] : all
    const batch = data?.batch ?? 50
    let ready = 0
    setDone(0)
    try {
      for (let at = 0; at < wanted.length; at += batch) {
        ready += (await send<{ done: number }>("POST", `${ACCOUNTS}/homes`, { usernames: wanted.slice(at, at + batch) })).done
        setDone(ready)
      }
      toast.success(`${ready} klasör onarıldı`)
      setUsername("")
    } catch (e) {
      toast.error(`${ready} klasörden sonra durdu`, { description: errorText(e) })
    } finally {
      setDone(null)
    }
  }

  return (
    <div className="max-w-2xl rounded-lg border p-4">
      {error ? (
        <LoadError error={error} />
      ) : (
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div className="grid gap-1">
            <h3 className="text-sm font-medium">Ev klasörleri</h3>
            <p className="text-muted-foreground text-sm tabular-nums">
              {data ? `${data.students.length} öğrenci, ${data.staff.length} personel` : "…"}
            </p>
          </div>
          <div className="flex items-end gap-2">
            <Input
              aria-label="Kullanıcı adı"
              placeholder="Kullanıcı adı (boş: hepsi)"
              autoCapitalize="none"
              spellCheck={false}
              className="w-56"
              disabled={done !== null}
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
            <Button variant="outline" disabled={!all.length || done !== null} onClick={() => setAsking(true)}>
              {done !== null && <Spinner />}
              {done === null ? "Onar" : `${done} / ${one ? 1 : all.length}`}
            </Button>
          </div>
        </div>
      )}
      <Confirm
        open={asking}
        onOpenChange={setAsking}
        title={one ? `${one} klasörü onarılsın mı?` : `${all.length} klasör onarılsın mı?`}
        description="Klasör, izinler ve kota yeniden ayarlanır. Dosyalara dokunulmaz."
        action="Onar"
        onConfirm={async () => void repair()}
      />
    </div>
  )
}
