"use client"

import { useState, type FormEvent, type ReactNode } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { FileUpIcon, TriangleAlertIcon } from "lucide-react"

import { ACCOUNTS, send, upload, type ImportPreview, type Outcome, type Review } from "@/lib/api"
import { plural } from "@/lib/format"
import { PageHeader } from "@/components/states"
import { SimpleSelect } from "@/components/simple-select"
import { Alert, AlertAction, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Spinner } from "@/components/ui/spinner"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { Decisions } from "@/features/accounts/decisions-view"
import {
  PasswordsDialog,
  currentSchoolYear,
  errorText,
  outcomeSummary,
  schoolYear,
} from "@/features/accounts/shared"

export function ImportView() {
  const [tab, setTab] = useState("upload")
  const [preview, setPreview] = useState<ImportPreview | null>(null)
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  const [done, setDone] = useState<Outcome | null>(null)
  const { data: reviews } = useSWR<{ reviews: Review[] }>(`${ACCOUNTS}/reviews`)
  const open = reviews?.reviews.length ?? 0

  return (
    <>
      <PageHeader
        title="Import"
        description="Upload the school's student list (an e-Okul export, or any .xlsx, .xls or .csv with number, name and class columns). You see what would change before anything does; rows it can't settle wait under Decisions."
      />
      <Tabs value={tab} onValueChange={(value) => setTab(String(value))}>
        <TabsList>
          <TabsTrigger value="upload">Upload</TabsTrigger>
          <TabsTrigger value="decisions">
            Decisions
            {open > 0 && (
              <Badge variant="destructive" className="ml-1 h-4 min-w-4 px-1 tabular-nums">
                {open}
              </Badge>
            )}
          </TabsTrigger>
        </TabsList>
        <TabsContent value="upload" className="flex flex-col gap-4 pt-2">
          {preview ? (
            <Preview
              preview={preview}
              onCancel={() => setPreview(null)}
              onApplied={(out) => {
                setPreview(null)
                setDone(out)
                setOutcome(out)
              }}
            />
          ) : (
            <>
              {done && (
                <Alert className="max-w-2xl">
                  <AlertTitle>Imported</AlertTitle>
                  <AlertDescription>{outcomeSummary(done).join(". ") || "Nothing needed changing."}</AlertDescription>
                  {done.reviews > 0 && (
                    <AlertAction>
                      <Button size="sm" variant="outline" onClick={() => setTab("decisions")}>
                        Decide now
                      </Button>
                    </AlertAction>
                  )}
                </Alert>
              )}
              <Upload onPreview={setPreview} />
            </>
          )}
        </TabsContent>
        <TabsContent value="decisions" className="flex flex-col gap-4 pt-2">
          <Decisions />
        </TabsContent>
      </Tabs>
      <PasswordsDialog outcome={outcome} title="New accounts" onClose={() => setOutcome(null)} />
    </>
  )
}

function Upload({ onPreview }: { onPreview: (preview: ImportPreview) => void }) {
  const now = currentSchoolYear()
  const [file, setFile] = useState<File | null>(null)
  const [year, setYear] = useState(String(now))
  const [partial, setPartial] = useState(false)
  const [klass, setKlass] = useState("")
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!file) return
    setBusy(true)
    try {
      const params = new URLSearchParams({ name: file.name, year, partial: partial ? "1" : "0" })
      if (klass.trim()) params.set("class", klass.trim())
      onPreview(await upload<ImportPreview>(`${ACCOUNTS}/import/preview?${params}`, file))
    } catch (err) {
      toast.error("Couldn't read the file", { description: errorText(err) })
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card className="max-w-2xl">
      <form onSubmit={submit} className="contents">
        <CardHeader>
          <CardTitle>Student list</CardTitle>
          <CardDescription>
            The file is read and deleted at once; nothing changes until you confirm on the next step.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4">
          <div className="grid gap-1.5">
            <Label htmlFor="file">File</Label>
            <Input
              id="file"
              type="file"
              accept=".xlsx,.xls,.csv"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            />
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="grid gap-1.5">
              <Label>School year</Label>
              <SimpleSelect
                value={year}
                onChange={setYear}
                options={[now, now + 1].map((y) => ({ value: String(y), label: schoolYear(y) }))}
                label="School year"
              />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="class">Class, if the file has none</Label>
              <Input id="class" placeholder="9-A" value={klass} onChange={(e) => setKlass(e.target.value)} />
            </div>
          </div>
          <Label className="flex items-start gap-2 font-normal">
            <Checkbox checked={partial} onCheckedChange={(on) => setPartial(on === true)} className="mt-0.5" />
            <span>
              Only part of the school (one class, new students): don&apos;t disable students who aren&apos;t in this
              file.
            </span>
          </Label>
        </CardContent>
        <CardFooter>
          <Button type="submit" disabled={!file || busy}>
            {busy ? <Spinner /> : <FileUpIcon />} Preview
          </Button>
        </CardFooter>
      </form>
    </Card>
  )
}

function Preview({
  preview,
  onCancel,
  onApplied,
}: {
  preview: ImportPreview
  onCancel: () => void
  onApplied: (out: Outcome) => void
}) {
  const { mutate } = useSWRConfig()
  const [confirm, setConfirm] = useState("")
  const [busy, setBusy] = useState(false)
  const disabling = preview.disable.length
  const changes = preview.create.length + preview.move.length + preview.reactivate.length + disabling
  const confirmed = disabling === 0 || confirm.trim() === String(disabling)

  async function apply() {
    setBusy(true)
    try {
      const out = await send<Outcome>("POST", `${ACCOUNTS}/import/${preview.id}/apply`, {
        confirm: disabling ? Number(confirm.trim()) : undefined,
      })
      await mutate((key) => typeof key === "string" && key.startsWith(ACCOUNTS))
      onApplied(out)
    } catch (e) {
      toast.error("Couldn't apply it", { description: errorText(e) })
    } finally {
      setBusy(false)
    }
  }

  const tabs: { value: string; label: string; count: number; body: ReactNode }[] = [
    {
      value: "create",
      label: "New",
      count: preview.create.length,
      body: (
        <Rows
          head={["Username", "Number", "Name", "Class"]}
          rows={preview.create.map((r) => [r.username ?? "—", r.number ?? "", r.name, r.class ?? "—"])}
        />
      ),
    },
    {
      value: "move",
      label: "Class changes",
      count: preview.move.length,
      body: (
        <Rows
          head={["Username", "Name", "From", "To"]}
          rows={preview.move.map((r) => [r.username, r.name, r.from ?? "—", r.to])}
        />
      ),
    },
    {
      value: "reactivate",
      label: "Back",
      count: preview.reactivate.length,
      body: (
        <Rows head={["Username", "Name", "Class"]} rows={preview.reactivate.map((r) => [r.username ?? "", r.name, r.class ?? "—"])} />
      ),
    },
    {
      value: "disable",
      label: "Leaving",
      count: disabling,
      body: (
        <Rows head={["Username", "Name", "Class"]} rows={preview.disable.map((r) => [r.username ?? "", r.name, r.class ?? "—"])} />
      ),
    },
    {
      value: "review",
      label: "To decide",
      count: preview.review.length,
      body: (
        <Rows
          head={["Number", "Name", "Class", "Why"]}
          rows={preview.review.map((r) => [r.number, r.name, r.class, r.reason])}
        />
      ),
    },
  ]
  const first = tabs.find((t) => t.count > 0)?.value ?? "create"

  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm">
        {plural(preview.read, "student")} read for {schoolYear(preview.year)}
        {preview.partial ? " (part of the school)" : ""}: {plural(preview.unchanged, "student")} unchanged
        {preview.duplicates ? `, ${plural(preview.duplicates, "repeated row")} ignored` : ""}
        {preview.skipped ? `, ${plural(preview.skipped, "line")} skipped (titles, totals, blanks)` : ""}.
      </p>
      <Tabs defaultValue={first}>
        <TabsList className="flex-wrap">
          {tabs.map((t) => (
            <TabsTrigger key={t.value} value={t.value} disabled={t.count === 0}>
              {t.label} <span className="text-muted-foreground tabular-nums">{t.count}</span>
            </TabsTrigger>
          ))}
        </TabsList>
        {tabs.map((t) => (
          <TabsContent key={t.value} value={t.value} className="pt-2">
            {t.body}
          </TabsContent>
        ))}
      </Tabs>
      {preview.review.length > 0 && (
        <p className="text-muted-foreground text-sm">
          Rows to decide aren&apos;t changed by this import: they wait on the Decisions tab.
        </p>
      )}
      {disabling > 0 && (
        <Alert variant="destructive">
          <TriangleAlertIcon />
          <AlertTitle>{plural(disabling, "student")} would be disabled</AlertTitle>
          <AlertDescription className="grid gap-2">
            <span>
              They aren&apos;t in this file. If it&apos;s only part of the school, start over and tick &ldquo;Only part of
              the school&rdquo;. To go ahead, type {disabling}.
            </span>
            <Input
              className="max-w-32"
              inputMode="numeric"
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              aria-label={`Type ${disabling} to confirm`}
            />
          </AlertDescription>
        </Alert>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button disabled={busy || changes === 0 || !confirmed} onClick={() => void apply()}>
          {busy && <Spinner />} {changes === 0 ? "Nothing to change" : `Apply ${plural(changes, "change")}`}
        </Button>
        <Button variant="outline" disabled={busy} onClick={onCancel}>
          Start over
        </Button>
        {busy && (
          <span className="text-muted-foreground text-sm">
            Making accounts and home folders: a whole school takes a few minutes. Keep this page open.
          </span>
        )}
      </div>
    </div>
  )
}

function Rows({ head, rows }: { head: string[]; rows: string[][] }) {
  return (
    <div className="max-h-[28rem] overflow-auto rounded-lg border">
      <Table>
        <TableHeader>
          <TableRow>
            {head.map((h) => (
              <TableHead key={h}>{h}</TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row, i) => (
            <TableRow key={i}>
              {row.map((cell, j) => (
                <TableCell key={j} className={j === 0 ? "font-mono" : undefined}>
                  {cell}
                </TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}
