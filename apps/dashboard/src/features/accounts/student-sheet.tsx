"use client"

import { useState, type FormEvent } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { ArchiveIcon, ArchiveXIcon, KeyRoundIcon, MonitorCheckIcon, MonitorXIcon, Trash2Icon, UserCheckIcon, UserXIcon } from "lucide-react"

import { ACCOUNTS, send, type ClassInfo, type Outcome, type StudentPage, type StudentRow } from "@/lib/api"
import { formatTime } from "@/lib/format"
import { actionLabel } from "@/lib/labels"
import { useMe } from "@/components/session"
import { LoadError, TableSkeleton } from "@/components/states"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Separator } from "@/components/ui/separator"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { FlagCard } from "@/features/flags/flags"
import { Confirm, PasswordsDialog, errorText, schoolYear, useLeaverFate } from "@/features/accounts/shared"

export function StudentSheet(props: {
  username: string | null
  classes: ClassInfo[]
  onClose: () => void
  onReset: (student: StudentRow) => void
  /** The username changed with the number (ADR 0030). */
  onRenamed: (username: string) => void
}) {
  const key = props.username ? `${ACCOUNTS}/students/${props.username}` : null
  const { data, error, isLoading } = useSWR<StudentPage>(key)
  return (
    <Sheet open={props.username !== null} onOpenChange={(open) => !open && props.onClose()}>
      <SheetContent className="gap-0 data-[side=right]:w-full data-[side=right]:sm:max-w-xl">
        <SheetHeader>
          <SheetTitle>{data?.name ?? props.username}</SheetTitle>
          <SheetDescription>
            {data
              ? `${data.username} · ${data.class ?? "sınıfsız"} (${schoolYear(data.year)}) · ${data.status === "active" ? "aktif" : "devre dışı"}`
              : " "}
          </SheetDescription>
        </SheetHeader>
        <ScrollArea className="min-h-0 flex-1">
          <div className="flex flex-col gap-5 px-4 pb-6">
            {error ? (
              <LoadError error={error} />
            ) : isLoading || !data ? (
              <TableSkeleton rows={4} />
            ) : (
              <Editor key={`${data.username}-${data.number}-${data.status}-${data.class}-${data.name}`} student={data} {...props} />
            )}
          </div>
        </ScrollArea>
      </SheetContent>
    </Sheet>
  )
}

function Editor({
  student,
  classes,
  onReset,
  onRenamed,
  onClose,
}: {
  student: StudentPage
  classes: ClassInfo[]
  onReset: (student: StudentRow) => void
  onRenamed: (username: string) => void
  onClose: () => void
}) {
  const me = useMe()
  const { mutate } = useSWRConfig()
  const [given, setGiven] = useState(student.given)
  const [surname, setSurname] = useState(student.surname)
  const [klass, setKlass] = useState(student.class ?? "")
  const [busy, setBusy] = useState(false)
  const [disabling, setDisabling] = useState(false)
  const [removing, setRemoving] = useState(false)
  const fate = useLeaverFate(disabling)
  const [number, setNumber] = useState(student.number)
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  const active = student.status === "active"

  async function change(body: Record<string, unknown>, done: string) {
    setBusy(true)
    try {
      const out = await send<Outcome>("PATCH", `${ACCOUNTS}/students/${student.username}?year=${student.year}`, body)
      if (out.renumbered.length) onRenamed(out.renumbered[0].to)
      await mutate((key) => typeof key === "string" && key.startsWith(ACCOUNTS))
      if (out.passwords.length) setOutcome(out)
      else toast.success(done)
    } catch (e) {
      toast.error("Değiştirilemedi", { description: errorText(e) })
    } finally {
      setBusy(false)
    }
  }

  function saveName(e: FormEvent) {
    e.preventDefault()
    void change({ given, surname }, "Ad değiştirildi")
  }

  function saveNumber(e: FormEvent) {
    e.preventDefault()
    void change({ number }, `Yeni numarası: ${number.trim()}`)
  }

  async function remove() {
    try {
      await send<Outcome>("DELETE", `${ACCOUNTS}/students/${student.username}`)
    } catch (e) {
      toast.error("Silinemedi", { description: errorText(e) })
      throw e
    }
    onClose()
    toast.success("Hesap silindi")
    void mutate((key) => typeof key === "string" && key.startsWith(ACCOUNTS) && !key.includes(`/students/${student.username}`))
  }

  function saveClass(e: FormEvent) {
    e.preventDefault()
    void change({ class: klass }, `Yeni sınıfı: ${klass}`)
  }

  const details: [string, string][] = [
    ["Okul no", student.number],
    ["Hesap açılışı", schoolYear(student.createdYear)],
    ["Dosyaları", student.keepFiles ? "saklanıyor" : "silinebilir"],
    ["Genel bilgisayar", student.generalPcs ? "izinli" : "izinsiz"],
    ...(student.leftOn ? ([["Devre dışı", student.leftOn]] as [string, string][]) : []),
  ]

  return (
    <>
      <dl className="grid grid-cols-[8rem_1fr] gap-x-4 gap-y-2 pt-2 text-sm">
        {details.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-muted-foreground">{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>

      <div className="flex flex-wrap gap-2">
        {active ? (
          <>
            <Button variant="outline" onClick={() => onReset(student)}>
              <KeyRoundIcon /> Şifre sıfırla
            </Button>
            <Button
              variant="outline"
              disabled={busy}
              onClick={() =>
                void change({ generalPcs: !student.generalPcs }, student.generalPcs ? "Genel bilgisayar izni kaldırıldı" : "Genel bilgisayar izni verildi")
              }
            >
              {student.generalPcs ? <MonitorXIcon /> : <MonitorCheckIcon />}
              {student.generalPcs ? "Genel bilgisayar iznini kaldır" : "Genel bilgisayar izni ver"}
            </Button>
            <Button variant="outline" disabled={busy} onClick={() => setDisabling(true)}>
              <UserXIcon /> Devre dışı bırak
            </Button>
          </>
        ) : (
          <Button
            variant="outline"
            disabled={busy || !klass.trim()}
            onClick={() => void change({ active: true, class: klass }, "Yeniden etkinleştirildi")}
          >
            <UserCheckIcon /> Yeniden etkinleştir{klass.trim() ? ` (${klass.trim()})` : ""}
          </Button>
        )}
        <Button
          variant="outline"
          disabled={busy}
          onClick={() =>
            void change({ keepFiles: !student.keepFiles }, student.keepFiles ? "Dosyaları saklanmayacak" : "Dosyaları saklanacak")
          }
        >
          {student.keepFiles ? <ArchiveXIcon /> : <ArchiveIcon />}
          {student.keepFiles ? "Dosya saklamayı kaldır" : "Dosyaları saklansın"}
        </Button>
        {!student.keepFiles && (
          <Button variant="outline" disabled={busy} onClick={() => setRemoving(true)}>
            <Trash2Icon /> Sil
          </Button>
        )}
      </div>

      {me.role && <FlagCard account={student.username} />}

      <Separator />

      <form onSubmit={saveName} className="grid gap-3">
        <div className="text-sm font-medium">Ad Soyad</div>
        <div className="grid grid-cols-2 gap-2">
          <div className="grid gap-1.5">
            <Label htmlFor="given">Ad</Label>
            <Input id="given" value={given} onChange={(e) => setGiven(e.target.value)} />
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor="surname">Soyad</Label>
            <Input id="surname" value={surname} onChange={(e) => setSurname(e.target.value)} />
          </div>
        </div>
        <div>
          <Button
            type="submit"
            size="sm"
            disabled={busy || (given === student.given && surname === student.surname) || !given.trim() || !surname.trim()}
          >
            Adı değiştir
          </Button>
        </div>
      </form>

      <form onSubmit={saveNumber} className="grid gap-1.5">
        <Label htmlFor="number">Okul no ve kullanıcı adı</Label>
        <div className="flex items-center gap-2">
          <Input id="number" inputMode="numeric" className="flex-1" value={number} onChange={(e) => setNumber(e.target.value)} />
          <Button
            type="submit"
            size="sm"
            disabled={busy || !/^[0-9]{1,9}$/.test(number.trim()) || (number.trim() === student.number && student.username === student.number)}
          >
            Numarayı değiştir
          </Button>
        </div>
      </form>

      <form onSubmit={saveClass} className="grid gap-3">
        <div className="text-sm font-medium">Sınıf ({schoolYear(student.year)})</div>
        <div className="flex items-end gap-2">
          <div className="grid flex-1 gap-1.5">
            <Label htmlFor="class">{active ? "Yeni sınıf" : "Etkinleşince sınıfı"}</Label>
            <Input
              id="class"
              list="known-classes"
              placeholder="9-A"
              value={klass}
              onChange={(e) => setKlass(e.target.value)}
            />
            <datalist id="known-classes">
              {classes.map((c) => (
                <option key={c.name} value={c.name} />
              ))}
            </datalist>
          </div>
          {active && (
            <Button type="submit" size="sm" disabled={busy || !klass.trim() || klass === student.class}>
              Taşı
            </Button>
          )}
        </div>
      </form>

      <Separator />

      <div className="grid gap-2">
        <div className="text-sm font-medium">Sınıflar</div>
        <ul className="text-sm">
          {student.classes.map((c) => (
            <li key={c.year} className="flex justify-between py-0.5">
              <span className="text-muted-foreground">{schoolYear(c.year)}</span>
              <span>{c.class}</span>
            </li>
          ))}
        </ul>
      </div>

      <div className="grid gap-2">
        <div className="text-sm font-medium">Geçmiş</div>
        <ul className="divide-y text-sm">
          {student.history.map((h, i) => (
            <li key={i} className="flex flex-col py-1.5">
              <span>
                {actionLabel(h.action)}
                {h.detail && <span className="text-muted-foreground"> · {h.detail}</span>}
              </span>
              <span className="text-muted-foreground text-xs">
                {formatTime(h.at)}{h.by ? ` · ${h.by}` : ""}
              </span>
            </li>
          ))}
        </ul>
      </div>

      <Confirm
        open={disabling}
        onOpenChange={setDisabling}
        title={`${student.name} devre dışı bırakılsın mı?`}
        description={`Giriş yapamaz. ${student.keepFiles ? "Dosyaları saklanır." : fate}`}
        action="Devre dışı bırak"
        destructive
        onConfirm={() => change({ active: false }, "Devre dışı bırakıldı")}
      />
      <Confirm
        open={removing}
        onOpenChange={setRemoving}
        title={`${student.name} silinsin mi?`}
        description="Hesabı, dosyaları ve kayıtları silinir. Geri alınamaz."
        action="Sil"
        destructive
        onConfirm={remove}
      />
      <PasswordsDialog outcome={outcome} title="Yeniden etkinleştirildi" onClose={() => setOutcome(null)} />
    </>
  )
}
