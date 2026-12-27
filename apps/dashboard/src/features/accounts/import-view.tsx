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
        title="İçe aktar"
        description="e-Okul listesi ya da no, ad ve sınıf sütunları olan .xlsx, .xls, .csv dosyası."
      />
      <Tabs value={tab} onValueChange={(value) => setTab(String(value))}>
        <TabsList>
          <TabsTrigger value="upload">Yükle</TabsTrigger>
          <TabsTrigger value="decisions">
            Kararlar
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
                  <AlertTitle>İçe aktarıldı</AlertTitle>
                  <AlertDescription>{outcomeSummary(done).join(". ") || "Değişiklik gerekmedi."}</AlertDescription>
                  {done.reviews > 0 && (
                    <AlertAction>
                      <Button size="sm" variant="outline" onClick={() => setTab("decisions")}>
                        Karar ver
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
      <PasswordsDialog outcome={outcome} title="Yeni hesaplar" onClose={() => setOutcome(null)} />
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
      toast.error("Dosya okunamadı", { description: errorText(err) })
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card className="max-w-2xl">
      <form onSubmit={submit} className="contents">
        <CardHeader>
          <CardTitle>Öğrenci listesi</CardTitle>
          <CardDescription>Onaylayana kadar hiçbir şey değişmez.</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4">
          <div className="grid gap-1.5">
            <Label htmlFor="file">Dosya</Label>
            <Input
              id="file"
              type="file"
              accept=".xlsx,.xls,.csv"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            />
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="grid gap-1.5">
              <Label>Öğretim yılı</Label>
              <SimpleSelect
                value={year}
                onChange={setYear}
                options={[now, now + 1].map((y) => ({ value: String(y), label: schoolYear(y) }))}
                label="Öğretim yılı"
              />
            </div>
            <div className="grid gap-1.5">
              <Label htmlFor="class">Dosyada sınıf yoksa</Label>
              <Input id="class" placeholder="9-A" value={klass} onChange={(e) => setKlass(e.target.value)} />
            </div>
          </div>
          <Label className="flex items-start gap-2 font-normal">
            <Checkbox checked={partial} onCheckedChange={(on) => setPartial(on === true)} className="mt-0.5" />
            <span>Okulun yalnızca bir kısmı: listede olmayanları devre dışı bırakma</span>
          </Label>
        </CardContent>
        <CardFooter>
          <Button type="submit" disabled={!file || busy}>
            {busy ? <Spinner /> : <FileUpIcon />} Önizle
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
  const [remove, setRemove] = useState(false)
  const disabling = preview.disable.length
  const replaced = preview.replace.length
  const closing = disabling + replaced // what the server wants typed
  const changes = preview.create.length + preview.move.length + preview.reactivate.length + disabling
  const confirmed = closing === 0 || confirm.trim() === String(closing)

  async function apply() {
    setBusy(true)
    try {
      const out = await send<Outcome>("POST", `${ACCOUNTS}/import/${preview.id}/apply`, {
        confirm: closing ? Number(confirm.trim()) : undefined,
        remove,
      })
      await mutate((key) => typeof key === "string" && key.startsWith(ACCOUNTS))
      onApplied(out)
    } catch (e) {
      toast.error("Uygulanamadı", { description: errorText(e) })
    } finally {
      setBusy(false)
    }
  }

  const tabs: { value: string; label: string; count: number; body: ReactNode }[] = [
    {
      value: "create",
      label: "Yeni",
      count: preview.create.length,
      body: (
        <Rows
          head={["Kullanıcı adı", "No", "Ad Soyad", "Sınıf"]}
          rows={preview.create.map((r) => [r.username ?? "—", r.number ?? "", r.name, r.class ?? "—"])}
        />
      ),
    },
    {
      value: "move",
      label: "Sınıfı değişen",
      count: preview.move.length,
      body: (
        <Rows
          head={["Kullanıcı adı", "Ad Soyad", "Eski", "Yeni"]}
          rows={preview.move.map((r) => [r.username, r.name, r.from ?? "—", r.to])}
        />
      ),
    },
    {
      value: "reactivate",
      label: "Geri dönen",
      count: preview.reactivate.length,
      body: (
        <Rows head={["Kullanıcı adı", "Ad Soyad", "Sınıf"]} rows={preview.reactivate.map((r) => [r.username ?? "", r.name, r.class ?? "—"])} />
      ),
    },
    {
      value: "disable",
      label: "Ayrılan",
      count: disabling,
      body: (
        <Rows head={["Kullanıcı adı", "Ad Soyad", "Sınıf"]} rows={preview.disable.map((r) => [r.username ?? "", r.name, r.class ?? "—"])} />
      ),
    },
    {
      value: "replace",
      label: "Numarası yeni öğrenciye geçen",
      count: replaced,
      body: (
        <Rows
          head={["Kullanıcı adı", "Silinecek", "Ayrıldığı gün", "Yeni öğrenci"]}
          rows={preview.replace.map((r) => [r.username, r.name, r.leftOn ?? "—", r.new])}
        />
      ),
    },
    {
      value: "review",
      label: "Karar bekleyen",
      count: preview.review.length,
      body: (
        <Rows
          head={["No", "Ad Soyad", "Sınıf", "Neden"]}
          rows={preview.review.map((r) => [r.number, r.name, r.class, r.reason])}
        />
      ),
    },
  ]
  const first = tabs.find((t) => t.count > 0)?.value ?? "create"

  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm">
        {schoolYear(preview.year)}
        {preview.partial ? ", okulun bir kısmı" : ""}: {plural(preview.read, "öğrenci")} okundu,{" "}
        {plural(preview.unchanged, "öğrenci")} değişmedi
        {preview.duplicates ? `, ${plural(preview.duplicates, "tekrar")} atlandı` : ""}.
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
          Karar bekleyen satırlar Kararlar sekmesine düşer.
        </p>
      )}
      {closing > 0 && (
        <Alert variant="destructive">
          <TriangleAlertIcon />
          <AlertTitle>
            {[
              disabling ? `${plural(disabling, "öğrenci")} listede yok` : "",
              replaced ? `${plural(replaced, "eski hesap")} silinecek` : "",
            ]
              .filter(Boolean)
              .join(", ")}
          </AlertTitle>
          <AlertDescription className="grid gap-2">
            {disabling > 0 && (
              <SimpleSelect
                value={remove ? "remove" : "disable"}
                onChange={(v) => setRemove(v === "remove")}
                options={[
                  { value: "disable", label: "Listede olmayanları devre dışı bırak" },
                  { value: "remove", label: "Listede olmayanları hemen sil" },
                ]}
                className="w-80 max-w-full"
                label="Listede olmayanlar"
              />
            )}
            <span>
              {(remove || replaced > 0) && "Silinen hesapların dosyaları da silinir, geri alınamaz. "}
              Onaylamak için {closing} yazın.
            </span>
            <Input
              className="max-w-32"
              inputMode="numeric"
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              aria-label={`Onaylamak için ${closing} yazın`}
            />
          </AlertDescription>
        </Alert>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button disabled={busy || changes === 0 || !confirmed} onClick={() => void apply()}>
          {busy && <Spinner />} {changes === 0 ? "Değişiklik yok" : `${plural(changes, "değişikliği")} uygula`}
        </Button>
        <Button variant="outline" disabled={busy} onClick={onCancel}>
          Baştan başla
        </Button>
        {busy && (
          <span className="text-muted-foreground text-sm">
            Birkaç dakika sürebilir; sayfayı kapatmayın.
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
