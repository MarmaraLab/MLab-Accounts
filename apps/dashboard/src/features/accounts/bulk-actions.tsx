"use client"

import { useState, type FormEvent } from "react"
import { useSWRConfig } from "swr"
import { toast } from "sonner"
import { ArchiveIcon, ArchiveXIcon, ArrowRightLeftIcon, KeyRoundIcon, MonitorCheckIcon, MonitorXIcon, Trash2Icon, UserCheckIcon, UserXIcon, XIcon } from "lucide-react"

import { ACCOUNTS, send, type ClassInfo, type Outcome, type Student } from "@/lib/api"
import { plural } from "@/lib/format"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Spinner } from "@/components/ui/spinner"
import { Confirm, PasswordsDialog, errorText, outcomeSummary, useLeaverFate } from "@/features/accounts/shared"

type Action = "reset" | "move" | "disable" | "enable" | "allow-general" | "deny-general" | "keep-files" | "drop-files" | "remove"

interface BulkOutcome extends Outcome {
  failed: { username: string; error: string }[]
}

/**
 * Actions on the selected students. Reset, move, disable and the general PC permission apply to the active ones, enable to
 * the disabled ones; the server does each student on its own and says which it couldn't do.
 * Stays mounted with nothing selected: a reset clears the selection, and its passwords dialog
 * must outlive that.
 */
export function BulkActions({
  selected,
  classes,
  onClear,
}: {
  selected: Student[]
  classes: ClassInfo[]
  onClear: () => void
}) {
  const { mutate } = useSWRConfig()
  const [asking, setAsking] = useState<Action | null>(null)
  const fate = useLeaverFate(asking === "disable")
  // The students an open dialog acts on, fixed when it opens: the selection may change under it.
  const [target, setTarget] = useState<Student[]>([])
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  const active = selected.filter((s) => s.status === "active")
  const left = selected.filter((s) => s.status !== "active")
  const unkept = selected.filter((s) => !s.keepFiles)
  const kept = selected.filter((s) => s.keepFiles)
  const denied = active.filter((s) => !s.generalPcs)
  const allowed = active.filter((s) => s.generalPcs)
  const ask = (action: Action, students: Student[]) => {
    setTarget(students)
    setAsking(action)
  }

  async function run(action: Action, students: Student[], klass?: string) {
    let out: BulkOutcome
    try {
      out = await send<BulkOutcome>("POST", `${ACCOUNTS}/students/bulk`, {
        action,
        usernames: students.map((s) => s.username),
        ...(klass ? { class: klass } : {}),
        ...(action === "remove" ? { confirm: students.length } : {}),
      })
    } catch (e) {
      toast.error("Yapılamadı", { description: errorText(e) })
      throw e
    }
    onClear()
    void mutate((key) => typeof key === "string" && key.startsWith(ACCOUNTS))
    if (out.failed.length) {
      toast.error(`${plural(out.failed.length, "öğrenci")} için yapılamadı`, {
        description: out.failed
          .slice(0, 3)
          .map((f) => f.error)
          .join(" · ")
          .concat(out.failed.length > 3 ? " …" : ""),
      })
    }
    if (action === "allow-general" || action === "deny-general") {
      if (out.generalPcs.length)
        toast.success(`${plural(out.generalPcs.length, "öğrenci")}: genel bilgisayar izni ${action === "allow-general" ? "verildi" : "kaldırıldı"}`)
    } else if (action === "keep-files" || action === "drop-files") {
      if (out.kept.length)
        toast.success(`${plural(out.kept.length, "öğrencinin")} dosyaları ${action === "keep-files" ? "saklanacak" : "saklanmayacak"}`)
    } else if (action === "reset") {
      if (out.passwords.length) setOutcome(out)
    } else {
      const lines = outcomeSummary(out)
      if (lines.length) toast.success(lines.join(". "))
    }
  }

  return (
    <>
      {selected.length > 0 && (
        <div className="bg-muted/50 flex flex-wrap items-center gap-2 rounded-lg border px-3 py-2 text-sm">
          <span className="font-medium">{plural(selected.length, "öğrenci")} seçili</span>
          {active.length > 0 && (
            <>
              <Button size="sm" variant="outline" onClick={() => ask("reset", active)}>
                <KeyRoundIcon /> Şifre sıfırla
              </Button>
              <Button size="sm" variant="outline" onClick={() => ask("move", active)}>
                <ArrowRightLeftIcon /> Sınıfa taşı
              </Button>
              {denied.length > 0 && (
                <Button size="sm" variant="outline" onClick={() => void run("allow-general", denied).catch(() => {})}>
                  <MonitorCheckIcon /> Genel bilgisayar izni ver
                </Button>
              )}
              {allowed.length > 0 && (
                <Button size="sm" variant="outline" onClick={() => void run("deny-general", allowed).catch(() => {})}>
                  <MonitorXIcon /> İzni kaldır
                </Button>
              )}
              <Button size="sm" variant="outline" onClick={() => ask("disable", active)}>
                <UserXIcon /> Devre dışı bırak
              </Button>
            </>
          )}
          {left.length > 0 && (
            <Button size="sm" variant="outline" onClick={() => ask("enable", left)}>
              <UserCheckIcon /> Yeniden etkinleştir
            </Button>
          )}
          {unkept.length > 0 && (
            <Button size="sm" variant="outline" onClick={() => void run("keep-files", unkept).catch(() => {})}>
              <ArchiveIcon /> Dosyaları saklansın
            </Button>
          )}
          {kept.length > 0 && (
            <Button size="sm" variant="outline" onClick={() => void run("drop-files", kept).catch(() => {})}>
              <ArchiveXIcon /> Saklamayı kaldır
            </Button>
          )}
          {unkept.length > 0 && (
            <Button size="sm" variant="outline" onClick={() => ask("remove", unkept)}>
              <Trash2Icon /> Sil
            </Button>
          )}
          <Button size="sm" variant="ghost" className="ml-auto" onClick={onClear}>
            <XIcon /> Seçimi kaldır
          </Button>
        </div>
      )}

      <Confirm
        open={asking === "reset"}
        onOpenChange={(open) => !open && setAsking(null)}
        title={`${plural(target.length, "öğrenci")} için yeni şifre?`}
        description="Eski şifreler hemen geçersiz olur."
        action="Şifreleri sıfırla"
        onConfirm={() => run("reset", target)}
      />
      <Confirm
        open={asking === "disable"}
        onOpenChange={(open) => !open && setAsking(null)}
        title={`${plural(target.length, "öğrenci")} devre dışı bırakılsın mı?`}
        description={`Giriş yapamazlar. ${fate}`}
        action="Devre dışı bırak"
        destructive
        onConfirm={() => run("disable", target)}
      />
      <Confirm
        open={asking === "remove"}
        onOpenChange={(open) => !open && setAsking(null)}
        title={`${plural(target.length, "öğrencinin")} hesabı silinsin mi?`}
        description="Dosyaları ve kayıtları da silinir. Geri alınamaz."
        action="Sil"
        destructive
        typed={target.length}
        onConfirm={() => run("remove", target)}
      />
      <ClassDialog
        open={asking === "move"}
        onClose={() => setAsking(null)}
        title="Sınıfa taşı"
        count={target.length}
        label="Yeni sınıf"
        required
        action="Taşı"
        classes={classes}
        onSubmit={(klass) => run("move", target, klass)}
      />
      <ClassDialog
        open={asking === "enable"}
        onClose={() => setAsking(null)}
        title="Yeniden etkinleştir"
        count={target.length}
        label="Sınıf"
        placeholder="Bu yılki sınıfı"
        action="Etkinleştir"
        classes={classes}
        onSubmit={(klass) => run("enable", target, klass)}
      />
      <PasswordsDialog outcome={outcome} title="Yeni şifreler" onClose={() => setOutcome(null)} />
    </>
  )
}

function ClassDialog(props: {
  open: boolean
  onClose: () => void
  title: string
  count: number
  label: string
  placeholder?: string
  required?: boolean
  action: string
  classes: ClassInfo[]
  onSubmit: (klass: string) => Promise<void>
}) {
  const [klass, setKlass] = useState("")
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    try {
      await props.onSubmit(klass.trim())
      setKlass("")
      props.onClose()
    } catch {
      // run() showed the error; the dialog stays open to try again.
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open={props.open} onOpenChange={(open) => !open && !busy && props.onClose()}>
      <DialogContent className="sm:max-w-sm">
        <form onSubmit={(e) => void submit(e)} className="grid gap-4">
          <DialogHeader>
            <DialogTitle>{props.title}</DialogTitle>
            <DialogDescription>{plural(props.count, "öğrenci")}</DialogDescription>
          </DialogHeader>
          <div className="grid gap-2">
            <Label htmlFor="bulk-class">{props.label}</Label>
            <Input
              id="bulk-class"
              list="bulk-classes"
              value={klass}
              onChange={(e) => setKlass(e.target.value)}
              placeholder={props.placeholder ?? "9-A"}
              required={props.required}
              autoComplete="off"
            />
            <datalist id="bulk-classes">
              {props.classes.map((c) => (
                <option key={c.name} value={c.name} />
              ))}
            </datalist>
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" disabled={busy} onClick={props.onClose}>
              Vazgeç
            </Button>
            <Button type="submit" disabled={busy || (props.required && !klass.trim())}>
              {busy && <Spinner />} {props.action}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
