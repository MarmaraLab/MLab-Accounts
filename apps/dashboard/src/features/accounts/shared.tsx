"use client"

import { useState, type ReactNode } from "react"
import { toast } from "sonner"
import { CopyIcon, PrinterIcon, TriangleAlertIcon } from "lucide-react"

import type { Issued, Outcome } from "@/lib/api"
import { plural } from "@/lib/format"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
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

/** For matching names as people type them: Turkish lower case, then ASCII (ç→c, ı→i, …). */
export function fold(text: string): string {
  return text
    .toLocaleLowerCase("tr")
    .normalize("NFKD")
    .replace(/ı/g, "i")
    .replace(/[\u0300-\u036f]/g, "")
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
    toast.error("The browser blocked the new tab", { description: "Allow pop-ups for this page, then try again." })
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
  if (out.created.length) lines.push(`${plural(out.created.length, "account")} created`)
  if (out.moved.length) lines.push(`${plural(out.moved.length, "student")} moved to a new class or renamed`)
  if (out.reactivated.length) lines.push(`${plural(out.reactivated.length, "account")} enabled again`)
  if (out.disabled.length) lines.push(`${plural(out.disabled.length, "account")} disabled`)
  if (out.reset.length) lines.push(`${plural(out.reset.length, "password")} reset`)
  if (out.reviews) lines.push(`${plural(out.reviews, "row")} waiting for a decision`)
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
              ? outcomeSummary(outcome ?? emptyOutcome).join(". ") || "Nothing changed."
              : issued.length === 1
                ? "It must be changed at the next sign-in. It's shown only now: print the slip or note it before closing."
                : "Each must be changed at the next sign-in. They're shown only now: print the slips or note them before closing."}
          </DialogDescription>
        </DialogHeader>
        {one ? (
          <OnePassword issued={one} />
        ) : issued.length > 0 ? (
          <ScrollArea className="max-h-80 rounded-lg border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Username</TableHead>
                  <TableHead>Name</TableHead>
                  <TableHead>Class</TableHead>
                  <TableHead>Password</TableHead>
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
            <AlertTitle>Not saved anywhere</AlertTitle>
            <AlertDescription>Once this closes, the only way to a password is a new reset.</AlertDescription>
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
              <PrinterIcon /> Print {issued.length === 1 ? "the slip" : plural(issued.length, "slip")}
            </Button>
          )}
          <Button variant={issued.length && !printed ? "outline" : "default"} onClick={close}>
            Close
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
            .then(() => toast.success("Copied"))
            .catch(() => toast.error("Couldn't copy: select it instead"))
        }
      >
        <CopyIcon /> Copy
      </Button>
    </div>
  )
}

export function errorText(e: unknown): string | undefined {
  return e instanceof Error ? e.message : undefined
}

/** Asks before a change; the action runs while the dialog shows it's busy. */
export function Confirm(props: {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  description: ReactNode
  action: string
  destructive?: boolean
  onConfirm: () => Promise<void>
}) {
  const [busy, setBusy] = useState(false)
  async function run() {
    setBusy(true)
    try {
      await props.onConfirm()
      props.onOpenChange(false)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Dialog open={props.open} onOpenChange={(open) => !busy && props.onOpenChange(open)}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{props.title}</DialogTitle>
          <DialogDescription>{props.description}</DialogDescription>
        </DialogHeader>
        <DialogFooter>
          <Button variant="outline" disabled={busy} onClick={() => props.onOpenChange(false)}>
            Cancel
          </Button>
          <Button variant={props.destructive ? "destructive" : "default"} disabled={busy} onClick={() => void run()}>
            {busy && <Spinner />} {props.action}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
