"use client"

import { useEffect, useMemo, useState } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { KeyRoundIcon, SearchIcon } from "lucide-react"

import { ACCOUNTS, send, type ClassInfo, type Outcome, type StudentList, type StudentRow } from "@/lib/api"
import { plural } from "@/lib/format"
import { useMe } from "@/components/session"
import { SimpleSelect } from "@/components/simple-select"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Confirm, PasswordsDialog, errorText, fold, schoolYear } from "@/features/accounts/shared"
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
        title={`Reset ${student?.name ?? ""}'s password?`}
        description={
          <>
            The old password stops working now. You&apos;ll see the new one once, to print or write down; the student
            changes it at their next sign-in. The reset is recorded under your name.
          </>
        }
        action="Reset password"
        onConfirm={async () => {
          try {
            const out = await send<Outcome>("POST", `${ACCOUNTS}/students/${student!.username}/reset`)
            setOutcome(out)
            void mutate((key) => typeof key === "string" && key.startsWith(`${ACCOUNTS}/students/`))
          } catch (e) {
            toast.error("Couldn't reset it", { description: errorText(e) })
          }
        }}
      />
      <PasswordsDialog outcome={outcome} title="New password" onClose={() => setOutcome(null)} />
    </>
  )
  return { reset: setStudent, dialogs }
}

/** Teachers: find a student and reset their password. A short search, active students only (ADR 0010). */
function FindStudent() {
  const [text, setText] = useState("")
  const [query, setQuery] = useState("")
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
      <PageHeader
        title="Students"
        description="Find a student who forgot their password and give them a new one. They change it at their next sign-in."
      />
      <div className="relative max-w-md">
        <SearchIcon className="text-muted-foreground absolute top-1/2 left-2.5 size-4 -translate-y-1/2" />
        <Input
          autoFocus
          placeholder="Name, username or school number"
          value={text}
          onChange={(e) => setText(e.target.value)}
          className="pl-8"
          aria-label="Find a student"
        />
      </div>
      {query.length < 2 ? (
        <p className="text-muted-foreground text-sm">Type at least two letters or digits.</p>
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
                  <TableHead>Name</TableHead>
                  <TableHead>Username</TableHead>
                  <TableHead>Class</TableHead>
                  <TableHead className="w-0" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.students.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={4} className="text-muted-foreground h-20 text-center">
                      No active student matches.
                    </TableCell>
                  </TableRow>
                )}
                {data.students.map((s) => (
                  <TableRow key={s.username}>
                    <TableCell className="font-medium">{s.name}</TableCell>
                    <TableCell className="font-mono">{s.username}</TableCell>
                    <TableCell>{s.class ?? "—"}</TableCell>
                    <TableCell>
                      <Button size="sm" variant="outline" onClick={() => reset(s)}>
                        <KeyRoundIcon /> Reset password
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          {data.more && (
            <p className="text-muted-foreground text-sm">More students match: type more of the name.</p>
          )}
        </>
      )}
      {dialogs}
    </>
  )
}

const ALL = "__all"

/** Account admins: every student, by class and status, with a sheet to edit each. */
function AllStudents() {
  const [status, setStatus] = useState("active")
  const [klass, setKlass] = useState(ALL)
  const [text, setText] = useState("")
  const [open, setOpen] = useState<string | null>(null)
  const { reset, dialogs } = useReset()

  const params = new URLSearchParams({ status })
  if (klass !== ALL) params.set("class", klass)
  const { data, error, isLoading } = useSWR<StudentList>(`${ACCOUNTS}/students?${params}`)
  const { data: classes } = useSWR<{ year: number; classes: ClassInfo[] }>(`${ACCOUNTS}/classes`)

  const shown = useMemo(() => {
    const q = fold(text.trim())
    if (!data || !q) return data?.students ?? []
    return data.students.filter(
      (s) => fold(s.name).includes(q) || s.username.includes(q) || s.number.includes(q),
    )
  }, [data, text])

  const classOptions = [
    { value: ALL, label: "All classes" },
    ...(classes?.classes ?? []).map((c) => ({ value: c.name, label: `${c.name} (${c.students})` })),
  ]

  return (
    <>
      <PageHeader
        title="Students"
        description={
          data
            ? `School year ${schoolYear(data.year)}. Open a student to rename them, change their class, disable or enable their account, or reset their password.`
            : undefined
        }
      />
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative w-full max-w-xs">
          <SearchIcon className="text-muted-foreground absolute top-1/2 left-2.5 size-4 -translate-y-1/2" />
          <Input
            placeholder="Name, username or number"
            value={text}
            onChange={(e) => setText(e.target.value)}
            className="pl-8"
            aria-label="Filter students"
          />
        </div>
        <SimpleSelect value={klass} onChange={setKlass} options={classOptions} className="w-40" label="Class" />
        <SimpleSelect
          value={status}
          onChange={setStatus}
          options={[
            { value: "active", label: "Active" },
            { value: "left", label: "Disabled" },
            { value: "all", label: "All" },
          ]}
          className="w-32"
          label="Status"
        />
        {data && <span className="text-muted-foreground text-sm">{plural(shown.length, "student")}</span>}
      </div>
      {error ? (
        <LoadError error={error} />
      ) : isLoading || !data ? (
        <TableSkeleton />
      ) : (
        <div className="rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead>Username</TableHead>
                <TableHead>Number</TableHead>
                <TableHead>Class</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="w-0" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {shown.length === 0 && (
                <TableRow>
                  <TableCell colSpan={6} className="text-muted-foreground h-24 text-center">
                    {data.students.length === 0 ? "No students yet: import the school's list first." : "No student matches."}
                  </TableCell>
                </TableRow>
              )}
              {shown.map((s) => (
                <TableRow key={s.username} className="cursor-pointer" onClick={() => setOpen(s.username)}>
                  <TableCell className="font-medium">{s.name}</TableCell>
                  <TableCell className="font-mono">{s.username}</TableCell>
                  <TableCell className="tabular-nums">{s.number}</TableCell>
                  <TableCell>{s.class ?? "—"}</TableCell>
                  <TableCell>
                    {s.status === "active" ? (
                      <Badge variant="secondary">active</Badge>
                    ) : (
                      <Badge variant="outline">disabled</Badge>
                    )}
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
                        <KeyRoundIcon /> Reset
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {data?.more && <p className="text-muted-foreground text-sm">Only the first students are listed: pick a class.</p>}
      <StudentSheet username={open} classes={classes?.classes ?? []} onClose={() => setOpen(null)} onReset={reset} />
      {dialogs}
    </>
  )
}
