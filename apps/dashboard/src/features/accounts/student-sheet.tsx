"use client"

import { useState, type FormEvent } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { KeyRoundIcon, UserCheckIcon, UserXIcon } from "lucide-react"

import { ACCOUNTS, send, type ClassInfo, type Outcome, type StudentPage, type StudentRow } from "@/lib/api"
import { formatTime } from "@/lib/format"
import { LoadError, TableSkeleton } from "@/components/states"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { ScrollArea } from "@/components/ui/scroll-area"
import { Separator } from "@/components/ui/separator"
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet"
import { Confirm, PasswordsDialog, errorText, schoolYear } from "@/features/accounts/shared"

export function StudentSheet(props: {
  username: string | null
  classes: ClassInfo[]
  onClose: () => void
  onReset: (student: StudentRow) => void
}) {
  const key = props.username ? `${ACCOUNTS}/students/${props.username}` : null
  const { data, error, isLoading } = useSWR<StudentPage>(key)
  return (
    <Sheet open={props.username !== null} onOpenChange={(open) => !open && props.onClose()}>
      <SheetContent className="w-full gap-0 sm:max-w-xl">
        <SheetHeader>
          <SheetTitle>{data?.name ?? props.username}</SheetTitle>
          <SheetDescription>
            {data
              ? `${data.username} · ${data.class ?? "no class"} in ${schoolYear(data.year)} · ${data.status === "active" ? "active" : "disabled"}`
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
              <Editor key={`${data.username}-${data.status}-${data.class}-${data.name}`} student={data} {...props} />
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
}: {
  student: StudentPage
  classes: ClassInfo[]
  onReset: (student: StudentRow) => void
}) {
  const { mutate } = useSWRConfig()
  const [given, setGiven] = useState(student.given)
  const [surname, setSurname] = useState(student.surname)
  const [klass, setKlass] = useState(student.class ?? "")
  const [busy, setBusy] = useState(false)
  const [disabling, setDisabling] = useState(false)
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  const active = student.status === "active"

  async function change(body: Record<string, unknown>, done: string) {
    setBusy(true)
    try {
      const out = await send<Outcome>("PATCH", `${ACCOUNTS}/students/${student.username}?year=${student.year}`, body)
      await mutate((key) => typeof key === "string" && key.startsWith(ACCOUNTS))
      if (out.passwords.length) setOutcome(out)
      else toast.success(done)
    } catch (e) {
      toast.error("Couldn't change it", { description: errorText(e) })
    } finally {
      setBusy(false)
    }
  }

  function saveName(e: FormEvent) {
    e.preventDefault()
    void change({ given, surname }, "Renamed")
  }

  function saveClass(e: FormEvent) {
    e.preventDefault()
    void change({ class: klass }, `Moved to ${klass}`)
  }

  const details: [string, string][] = [
    ["School number", student.number],
    ["Account since", schoolYear(student.createdYear)],
    ...(student.leftOn ? ([["Disabled on", student.leftOn]] as [string, string][]) : []),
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
              <KeyRoundIcon /> Reset password
            </Button>
            <Button variant="outline" disabled={busy} onClick={() => setDisabling(true)}>
              <UserXIcon /> Disable account
            </Button>
          </>
        ) : (
          <Button
            variant="outline"
            disabled={busy || !klass.trim()}
            onClick={() => void change({ active: true, class: klass }, "Enabled again")}
          >
            <UserCheckIcon /> Enable again{klass.trim() ? ` in ${klass.trim()}` : ""}
          </Button>
        )}
      </div>

      <Separator />

      <form onSubmit={saveName} className="grid gap-3">
        <div className="text-sm font-medium">Name</div>
        <div className="grid grid-cols-2 gap-2">
          <div className="grid gap-1.5">
            <Label htmlFor="given">Given names</Label>
            <Input id="given" value={given} onChange={(e) => setGiven(e.target.value)} />
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor="surname">Surname</Label>
            <Input id="surname" value={surname} onChange={(e) => setSurname(e.target.value)} />
          </div>
        </div>
        <div>
          <Button
            type="submit"
            size="sm"
            disabled={busy || (given === student.given && surname === student.surname) || !given.trim() || !surname.trim()}
          >
            Rename
          </Button>
        </div>
      </form>

      <form onSubmit={saveClass} className="grid gap-3">
        <div className="text-sm font-medium">Class in {schoolYear(student.year)}</div>
        <div className="flex items-end gap-2">
          <div className="grid flex-1 gap-1.5">
            <Label htmlFor="class">{active ? "Move to" : "Class when enabled again"}</Label>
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
              Move
            </Button>
          )}
        </div>
      </form>

      <Separator />

      <div className="grid gap-2">
        <div className="text-sm font-medium">Classes</div>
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
        <div className="text-sm font-medium">History</div>
        <ul className="divide-y text-sm">
          {student.history.map((h, i) => (
            <li key={i} className="flex flex-col py-1.5">
              <span>
                {h.action}
                {h.detail && <span className="text-muted-foreground"> · {h.detail}</span>}
              </span>
              <span className="text-muted-foreground text-xs">
                {formatTime(h.at)} · {h.by ?? "before changes were signed"}
              </span>
            </li>
          ))}
        </ul>
      </div>

      <Confirm
        open={disabling}
        onOpenChange={setDisabling}
        title={`Disable ${student.name}'s account?`}
        description="They can't sign in any more, and leave their class group. Their files are kept; you can enable the account again."
        action="Disable"
        destructive
        onConfirm={() => change({ active: false }, "Disabled")}
      />
      <PasswordsDialog outcome={outcome} title="Enabled again" onClose={() => setOutcome(null)} />
    </>
  )
}
