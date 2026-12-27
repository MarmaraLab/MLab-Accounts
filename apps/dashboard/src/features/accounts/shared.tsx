"use client"

import { useState, type ReactNode } from "react"
import useSWR from "swr"
import { toast } from "sonner"
import { CopyIcon, PrinterIcon, TriangleAlertIcon } from "lucide-react"

import { ACCOUNTS, type Issued, type Outcome, type Term } from "@/lib/api"
import { plural } from "@/lib/format"
import { Alert, AlertTitle } from "@/components/ui/alert"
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
import { ScrollArea } from "@/components/ui/scroll-area"
import { Spinner } from "@/components/ui/spinner"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"

/** School years are named by their first year, and start in July: 2026-27 is 2026. */
export function currentSchoolYear(today = new Date()): number {
  return today.getMonth() >= 6 ? today.getFullYear() : today.getFullYear() - 1
}

export function schoolYear(year: number): string {
  return `${year}-${String(year + 1).slice(2)}`
}

/**
 * Opens the slips in a new tab to print. The page is made here from the server's answer and
 * never saved: it holds new passwords.
 */
export function printSlips(html: string) {
  const url = URL.createObjectURL(new Blob([html], { type: "text/html" }))
  const tab = window.open(url)
  if (!tab) {
    URL.revokeObjectURL(url)
    toast.error("Tarayıcı yeni sekmeyi engelledi", { description: "Bu sayfa için açılır pencerelere izin verin." })
    return
  }
  tab.addEventListener("load", () => {
    tab.print()
    URL.revokeObjectURL(url)
  })
}

/** One line per thing an import, edit or decision did. */
export function outcomeSummary(out: Outcome): string[] {
  const lines: string[] = []
  if (out.created.length) lines.push(`${plural(out.created.length, "hesap")} açıldı`)
  if (out.moved.length) lines.push(`${plural(out.moved.length, "öğrencinin")} sınıfı veya adı değişti`)
  if (out.reactivated.length) lines.push(`${plural(out.reactivated.length, "hesap")} yeniden etkin`)
  if (out.renumbered.length) lines.push(`${plural(out.renumbered.length, "öğrencinin")} numarası değişti`)
  if (out.removed.length) lines.push(`${plural(out.removed.length, "hesap")} silindi`)
  if (out.disabled.length) lines.push(`${plural(out.disabled.length, "hesap")} devre dışı`)
  if (out.reset.length) lines.push(`${plural(out.reset.length, "şifre")} sıfırlandı`)
  if (out.reviews) lines.push(`${plural(out.reviews, "satır")} karar bekliyor`)
  return lines
}

/**
 * New passwords, shown once. They aren't stored anywhere (ADR 0010): closing this without printing
 * or noting them means resetting again.
 */
export function PasswordsDialog({
  outcome,
  title,
  onClose,
}: {
  outcome: Outcome | null
  title: string
  onClose: () => void
}) {
  const [printed, setPrinted] = useState(false)
  const issued = outcome?.passwords ?? []
  const one = issued.length === 1 ? issued[0] : null

  function close() {
    setPrinted(false)
    onClose()
  }

  return (
    <Dialog open={outcome !== null} onOpenChange={(open) => !open && close()}>
      <DialogContent className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            {issued.length === 0
              ? outcomeSummary(outcome ?? emptyOutcome).join(". ") || "Değişiklik yok."
              : "İlk girişte değiştirilmesi gerekir."}
          </DialogDescription>
        </DialogHeader>
        {one ? (
          <OnePassword issued={one} />
        ) : issued.length > 0 ? (
          <ScrollArea className="max-h-80 rounded-lg border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Kullanıcı adı</TableHead>
                  <TableHead>Ad Soyad</TableHead>
                  <TableHead>Sınıf</TableHead>
                  <TableHead>Şifre</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {issued.map((p) => (
                  <TableRow key={p.username}>
                    <TableCell className="font-mono">{p.username}</TableCell>
                    <TableCell>{p.name}</TableCell>
                    <TableCell>{p.class ?? "—"}</TableCell>
                    <TableCell className="font-mono">{p.password}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </ScrollArea>
        ) : null}
        {issued.length > 0 && !printed && (
          <Alert>
            <TriangleAlertIcon />
            <AlertTitle>Hiçbir yerde saklanmaz: kapatınca yeniden görülemez.</AlertTitle>
          </Alert>
        )}
        <DialogFooter>
          {outcome?.slips && (
            <Button
              variant={printed ? "outline" : "default"}
              onClick={() => {
                printSlips(outcome.slips!)
                setPrinted(true)
              }}
            >
              <PrinterIcon /> {issued.length === 1 ? "Kartı yazdır" : "Kartları yazdır"}
            </Button>
          )}
          <Button variant={issued.length && !printed ? "outline" : "default"} onClick={close}>
            Kapat
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

const emptyOutcome: Outcome = {
  created: [],
  moved: [],
  reactivated: [],
  disabled: [],
  reset: [],
  generalPcs: [],
  removed: [],
  kept: [],
  renumbered: [],
  homesDone: 0,
  reviews: 0,
  passwords: [],
  slips: null,
}

function OnePassword({ issued }: { issued: Issued }) {
  return (
    <div className="bg-muted/50 flex flex-col items-center gap-2 rounded-lg border p-6 text-center">
      <div className="text-muted-foreground text-sm">
        {issued.name} · <span className="font-mono">{issued.username}</span>
        {issued.class && <> · {issued.class}</>}
      </div>
      <div className="font-mono text-2xl font-semibold tracking-wide select-all">{issued.password}</div>
      <Button
        size="sm"
        variant="ghost"
        onClick={() =>
          void navigator.clipboard
            ?.writeText(issued.password)
            .then(() => toast.success("Kopyalandı"))
            .catch(() => toast.error("Kopyalanamadı"))
        }
      >
        <CopyIcon /> Kopyala
      </Button>
    </div>
  )
}

export function errorText(e: unknown): string | undefined {
  return e instanceof Error ? e.message : undefined
}

/** What happens to a disabled student's files (ADR 0030). Asked for only while `open`. */
export function useLeaverFate(open: boolean): string {
  const { data } = useSWR<Term>(open ? `${ACCOUNTS}/term` : null)
  if (!data) return ""
  return data.leaverDays === null ? "Dosyaları saklanır." : `${data.leaverDays} gün sonra hesabı ve dosyaları silinir.`
}

/** Asks before a change; the action runs while the dialog shows it's busy. */
export function Confirm(props: {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  description: ReactNode
  action: string
  destructive?: boolean
  /** Must be typed first, for what can't be undone. */
  typed?: number
  onConfirm: () => Promise<void>
}) {
  const [busy, setBusy] = useState(false)
  const [text, setText] = useState("")
  const ready = props.typed === undefined || text.trim() === String(props.typed)

  function change(open: boolean) {
    if (!open) setText("")
    props.onOpenChange(open)
  }
  async function run() {
    setBusy(true)
    try {
      await props.onConfirm()
      change(false)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Dialog open={props.open} onOpenChange={(open) => !busy && change(open)}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{props.title}</DialogTitle>
          <DialogDescription>{props.description}</DialogDescription>
        </DialogHeader>
        {props.typed !== undefined && (
          <div className="grid gap-1.5">
            <Label htmlFor="confirm-number">Onaylamak için {props.typed} yazın</Label>
            <Input
              id="confirm-number"
              className="max-w-32"
              inputMode="numeric"
              autoComplete="off"
              value={text}
              onChange={(e) => setText(e.target.value)}
            />
          </div>
        )}
        <DialogFooter>
          <Button variant="outline" disabled={busy} onClick={() => change(false)}>
            Vazgeç
          </Button>
          <Button variant={props.destructive ? "destructive" : "default"} disabled={busy || !ready} onClick={() => void run()}>
            {busy && <Spinner />} {props.action}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
