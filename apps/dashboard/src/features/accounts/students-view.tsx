"use client"

import { useEffect, useMemo, useState } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { FlagIcon, KeyRoundIcon, SearchIcon } from "lucide-react"

import { ACCOUNTS, send, type ClassInfo, type Outcome, type StudentList, type StudentRow } from "@/lib/api"
import { fold, plural } from "@/lib/format"
import { useMe } from "@/components/session"
import { SimpleSelect } from "@/components/simple-select"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Input } from "@/components/ui/input"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Confirm, PasswordsDialog, errorText, schoolYear } from "@/features/accounts/shared"
import { FlagMark, FlagsDialog, useFlags } from "@/features/flags/flags"
import { BulkActions } from "@/features/accounts/bulk-actions"
import { StudentSheet } from "@/features/accounts/student-sheet"

export function StudentsView() {
  const me = useMe()
  return me.accounts.admin ? <AllStudents /> : <FindStudent />
}

/** Resets a student's password, asking first, and shows the new one once. */
export function useReset() {
  const { mutate } = useSWRConfig()
  const [student, setStudent] = useState<StudentRow | null>(null)
  const [outcome, setOutcome] = useState<Outcome | null>(null)

  const dialogs = (
    <>
      <Confirm
        open={student !== null}
        onOpenChange={(open) => !open && setStudent(null)}
        title={`${student?.name ?? ""} için yeni şifre?`}
        description="Eski şifre hemen geçersiz olur."
        action="Şifreyi sıfırla"
        onConfirm={async () => {
          try {
            const out = await send<Outcome>("POST", `${ACCOUNTS}/students/${student!.username}/reset`)
            setOutcome(out)
            void mutate((key) => typeof key === "string" && key.startsWith(`${ACCOUNTS}/students/`))
          } catch (e) {
            toast.error("Sıfırlanamadı", { description: errorText(e) })
          }
        }}
      />
      <PasswordsDialog outcome={outcome} title="Yeni şifre" onClose={() => setOutcome(null)} />
    </>
  )
  return { reset: setStudent, dialogs }
}

/** Teachers: find a student and reset their password. A short search, active students only (ADR 0010). */
function FindStudent() {
  const [text, setText] = useState("")
  const [query, setQuery] = useState("")
  const lab = useMe().role !== null
  const [record, setRecord] = useState<string | null>(null)
  const flags = useFlags()
  const { reset, dialogs } = useReset()

  useEffect(() => {
    const timer = setTimeout(() => setQuery(text.trim()), 300)
    return () => clearTimeout(timer)
  }, [text])

  const { data, error, isLoading } = useSWR<StudentList>(
    query.length >= 2 ? `${ACCOUNTS}/students?q=${encodeURIComponent(query)}` : null,
  )

  return (
    <>
      <PageHeader title="Öğrenciler" />
      <div className="relative max-w-md">
        <SearchIcon className="text-muted-foreground absolute top-1/2 left-2.5 size-4 -translate-y-1/2" />
        <Input
          autoFocus
          placeholder="Ad, kullanıcı adı veya okul no"
          value={text}
          onChange={(e) => setText(e.target.value)}
          className="pl-8"
          aria-label="Öğrenci ara"
        />
      </div>
      {query.length < 2 ? (
        <p className="text-muted-foreground text-sm">En az iki karakter yazın.</p>
      ) : error ? (
        <LoadError error={error} />
      ) : isLoading || !data ? (
        <TableSkeleton rows={3} />
      ) : (
        <>
          <div className="rounded-lg border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Ad Soyad</TableHead>
                  <TableHead>Kullanıcı adı</TableHead>
                  <TableHead>Sınıf</TableHead>
                  <TableHead className="w-0" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.students.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={4} className="text-muted-foreground h-20 text-center">
                      Eşleşen öğrenci yok.
                    </TableCell>
                  </TableRow>
                )}
                {data.students.map((s) => (
                  <TableRow key={s.username}>
                    <TableCell className="font-medium">
                      <span className="flex items-center gap-2">
                        {s.name} <FlagMark entries={flags.of(s.username)} />
                      </span>
                    </TableCell>
                    <TableCell className="font-mono">{s.username}</TableCell>
                    <TableCell>{s.class ?? "—"}</TableCell>
                    <TableCell>
                      <div className="flex gap-2">
                        {lab && (
                          <Button size="sm" variant="outline" onClick={() => setRecord(s.username)}>
                            <FlagIcon /> Takip
                          </Button>
                        )}
                        <Button size="sm" variant="outline" onClick={() => reset(s)}>
                          <KeyRoundIcon /> Şifre sıfırla
                        </Button>
                      </div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          {data.more && (
            <p className="text-muted-foreground text-sm">Daha fazla sonuç var: aramayı daraltın.</p>
          )}
        </>
      )}
      <FlagsDialog account={record} onClose={() => setRecord(null)} />
      {dialogs}
    </>
  )
}

const ALL = "__all"
const GENERAL = "general" // active students allowed on general PCs
const KEPT = "kept" // whose files stay (ADR 0030), former students too

/** Account admins: every student, by class and status, with a sheet to edit each. */
function AllStudents() {
  const [status, setStatus] = useState("active")
  const [klass, setKlass] = useState(ALL)
  const [text, setText] = useState("")
  const [open, setOpen] = useState<string | null>(null)
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set())
  const flags = useFlags()
  const { reset, dialogs } = useReset()

  const params = new URLSearchParams({ status: status === GENERAL ? "active" : status === KEPT ? "all" : status })
  if (klass !== ALL) params.set("class", klass)
  const { data, error, isLoading } = useSWR<StudentList>(`${ACCOUNTS}/students?${params}`)
  const { data: classes } = useSWR<{ year: number; classes: ClassInfo[] }>(`${ACCOUNTS}/classes`)

  const shown = useMemo(() => {
    const q = fold(text.trim())
    const students = (data?.students ?? []).filter(
      (s) => (status !== GENERAL || s.generalPcs) && (status !== KEPT || s.keepFiles),
    )
    if (!q) return students
    return students.filter(
      (s) => fold(s.name).includes(q) || s.username.includes(q) || s.number.includes(q),
    )
  }, [data, text, status])

  // Only ticked rows on screen count: a filter that hides a row leaves it out of an action.
  const selected = shown.filter((s) => picked.has(s.username))
  const allTicked = shown.length > 0 && selected.length === shown.length
  const pick = (usernames: string[], on: boolean) =>
    setPicked((old) => {
      const next = new Set(old)
      for (const u of usernames) {
        if (on) next.add(u)
        else next.delete(u)
      }
      return next
    })

  const classOptions = [
    { value: ALL, label: "Tüm sınıflar" },
    ...(classes?.classes ?? []).map((c) => ({ value: c.name, label: `${c.name} (${c.students})` })),
  ]

  return (
    <>
      <PageHeader title="Öğrenciler" description={data ? `${schoolYear(data.year)} öğretim yılı` : undefined} />
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative w-full max-w-xs">
          <SearchIcon className="text-muted-foreground absolute top-1/2 left-2.5 size-4 -translate-y-1/2" />
          <Input
            placeholder="Ad, kullanıcı adı veya no"
            value={text}
            onChange={(e) => setText(e.target.value)}
            className="pl-8"
            aria-label="Öğrenci süz"
          />
        </div>
        <SimpleSelect value={klass} onChange={setKlass} options={classOptions} className="w-40" label="Sınıf" />
        <SimpleSelect
          value={status}
          onChange={setStatus}
          options={[
            { value: "active", label: "Aktif" },
            { value: "left", label: "Devre dışı" },
            { value: GENERAL, label: "Genel bilgisayar izinli" },
            { value: KEPT, label: "Dosyaları saklanan" },
            { value: "all", label: "Tümü" },
          ]}
          className="w-56"
          label="Durum"
        />
        {data && <span className="text-muted-foreground text-sm">{plural(shown.length, "öğrenci")}</span>}
      </div>
      <BulkActions selected={selected} classes={classes?.classes ?? []} onClear={() => setPicked(new Set())} />
      {error ? (
        <LoadError error={error} />
      ) : isLoading || !data ? (
        <TableSkeleton />
      ) : (
        <div className="rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-0">
                  <Checkbox
                    checked={allTicked}
                    disabled={shown.length === 0}
                    onCheckedChange={() => pick(shown.map((s) => s.username), !allTicked)}
                    aria-label="Hepsini seç"
                  />
                </TableHead>
                <TableHead>Ad Soyad</TableHead>
                <TableHead>Kullanıcı adı</TableHead>
                <TableHead>No</TableHead>
                <TableHead>Sınıf</TableHead>
                <TableHead>Durum</TableHead>
                <TableHead className="w-0" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {shown.length === 0 && (
                <TableRow>
                  <TableCell colSpan={7} className="text-muted-foreground h-24 text-center">
                    {data.students.length === 0 ? "Henüz öğrenci yok." : "Eşleşen öğrenci yok."}
                  </TableCell>
                </TableRow>
              )}
              {shown.map((s) => (
                <TableRow
                  key={s.username}
                  className="cursor-pointer"
                  data-state={picked.has(s.username) ? "selected" : undefined}
                  onClick={() => setOpen(s.username)}
                >
                  <TableCell onClick={(e) => e.stopPropagation()}>
                    <Checkbox
                      checked={picked.has(s.username)}
                      onCheckedChange={(on) => pick([s.username], on === true)}
                      aria-label={`${s.name} seç`}
                    />
                  </TableCell>
                  <TableCell className="font-medium">
                      <span className="flex items-center gap-2">
                        {s.name} <FlagMark entries={flags.of(s.username)} />
                      </span>
                    </TableCell>
                  <TableCell className="font-mono">{s.username}</TableCell>
                  <TableCell className="tabular-nums">{s.number}</TableCell>
                  <TableCell>{s.class ?? "—"}</TableCell>
                  <TableCell>
                    <span className="flex gap-1.5">
                      {s.status === "active" ? (
                        <Badge variant="secondary">aktif</Badge>
                      ) : (
                        <Badge variant="outline">devre dışı</Badge>
                      )}
                      {s.generalPcs && <Badge variant="outline">genel bilgisayar</Badge>}
                      {s.keepFiles && <Badge variant="outline">dosyaları saklanıyor</Badge>}
                    </span>
                  </TableCell>
                  <TableCell>
                    {s.status === "active" && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={(e) => {
                          e.stopPropagation()
                          reset(s)
                        }}
                      >
                        <KeyRoundIcon /> Sıfırla
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {data?.more && <p className="text-muted-foreground text-sm">Liste kısaltıldı: bir sınıf seçin.</p>}
      <StudentSheet username={open} classes={classes?.classes ?? []} onClose={() => setOpen(null)} onReset={reset} onRenamed={setOpen} />
      {dialogs}
    </>
  )
}
