"use client"

import { useState, type FormEvent } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { EllipsisIcon, KeyRoundIcon, PencilIcon, UserCheckIcon, UserPlusIcon, UserXIcon } from "lucide-react"

import { ACCOUNTS, send, type Outcome, type StaffMember, type StaffRole } from "@/lib/api"
import { formatTime } from "@/lib/format"
import { useMe } from "@/components/session"
import { SimpleSelect } from "@/components/simple-select"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Spinner } from "@/components/ui/spinner"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Confirm, PasswordsDialog, errorText } from "@/features/accounts/shared"

const ROLES = [
  { value: "teacher", label: "Teacher" },
  { value: "admin", label: "Lab PC admin" },
]

export function StaffView() {
  const me = useMe()
  const { mutate } = useSWRConfig()
  const { data, error, isLoading } = useSWR<{ staff: StaffMember[] }>(`${ACCOUNTS}/staff`)
  const [editing, setEditing] = useState<StaffMember | "new" | null>(null)
  const [resetting, setResetting] = useState<StaffMember | null>(null)
  const [disabling, setDisabling] = useState<StaffMember | null>(null)
  const [outcome, setOutcome] = useState<Outcome | null>(null)

  const refresh = () => mutate((key) => typeof key === "string" && key.startsWith(ACCOUNTS))

  async function change(member: StaffMember, body: Record<string, unknown>, done: string) {
    try {
      await send("PATCH", `${ACCOUNTS}/staff/${member.username}`, body)
      await refresh()
      toast.success(done)
    } catch (e) {
      toast.error("Couldn't change it", { description: errorText(e) })
    }
  }

  return (
    <>
      <PageHeader
        title="Staff"
        description="Teachers' and admins' accounts: a name.surname username, an H: drive, and the groups their role needs. Staff who leave are disabled, never deleted, and their usernames aren't given again."
      >
        <Button onClick={() => setEditing("new")}>
          <UserPlusIcon /> Add staff
        </Button>
      </PageHeader>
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
                <TableHead>Role</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Added</TableHead>
                <TableHead className="w-0" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.staff.length === 0 && (
                <TableRow>
                  <TableCell colSpan={6} className="text-muted-foreground h-24 text-center">
                    No staff accounts made here yet. Accounts made by hand in AD aren&apos;t listed.
                  </TableCell>
                </TableRow>
              )}
              {data.staff.map((m) => {
                const self = m.username.toLowerCase() === me.account.toLowerCase()
                const active = m.status === "active"
                return (
                  <TableRow key={m.username} className={active ? undefined : "text-muted-foreground"}>
                    <TableCell className="font-medium">{m.name}</TableCell>
                    <TableCell className="font-mono">{m.username}</TableCell>
                    <TableCell>
                      <div className="flex flex-wrap gap-1">
                        <Badge variant="secondary">{m.role === "admin" ? "Lab PC admin" : "Teacher"}</Badge>
                        {m.accounts && <Badge variant="outline">Account admin</Badge>}
                      </div>
                    </TableCell>
                    <TableCell>{active ? "active" : `disabled ${m.leftOn ?? ""}`}</TableCell>
                    <TableCell className="text-muted-foreground tabular-nums">{formatTime(m.createdAt)}</TableCell>
                    <TableCell>
                      <DropdownMenu>
                        <DropdownMenuTrigger render={<Button size="icon-sm" variant="ghost" aria-label="Actions" />}>
                          <EllipsisIcon />
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end" className="min-w-48">
                          <DropdownMenuItem onClick={() => setEditing(m)}>
                            <PencilIcon /> Edit
                          </DropdownMenuItem>
                          <DropdownMenuItem disabled={!active} onClick={() => setResetting(m)}>
                            <KeyRoundIcon /> Reset password
                          </DropdownMenuItem>
                          <DropdownMenuSeparator />
                          {active ? (
                            <DropdownMenuItem variant="destructive" disabled={self} onClick={() => setDisabling(m)}>
                              <UserXIcon /> Disable
                            </DropdownMenuItem>
                          ) : (
                            <DropdownMenuItem onClick={() => void change(m, { active: true }, "Enabled again")}>
                              <UserCheckIcon /> Enable again
                            </DropdownMenuItem>
                          )}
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
      <StaffDialog
        member={editing}
        self={editing !== null && editing !== "new" && editing.username.toLowerCase() === me.account.toLowerCase()}
        onClose={() => setEditing(null)}
        onSaved={async (out) => {
          await refresh()
          if (out) setOutcome(out)
          else toast.success("Saved")
        }}
      />
      <Confirm
        open={resetting !== null}
        onOpenChange={(open) => !open && setResetting(null)}
        title={`Reset ${resetting?.name ?? ""}'s password?`}
        description="The old password stops working now. You'll see the new one once; it must be changed at the next sign-in."
        action="Reset password"
        onConfirm={async () => {
          try {
            setOutcome(await send<Outcome>("POST", `${ACCOUNTS}/staff/${resetting!.username}/reset`))
            await refresh()
          } catch (e) {
            toast.error("Couldn't reset it", { description: errorText(e) })
          }
        }}
      />
      <Confirm
        open={disabling !== null}
        onOpenChange={(open) => !open && setDisabling(null)}
        title={`Disable ${disabling?.name ?? ""}'s account?`}
        description="They can't sign in to PCs or this dashboard any more. Their files and groups are kept, so enabling the account again restores it."
        action="Disable"
        destructive
        onConfirm={() => change(disabling!, { active: false }, "Disabled")}
      />
      <PasswordsDialog outcome={outcome} title="Password" onClose={() => setOutcome(null)} />
    </>
  )
}

function StaffDialog({
  member,
  self,
  onClose,
  onSaved,
}: {
  member: StaffMember | "new" | null
  self: boolean
  onClose: () => void
  onSaved: (out: Outcome | null) => Promise<void>
}) {
  return (
    <Dialog open={member !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        {member !== null && (
          <StaffForm
            key={member === "new" ? "new" : member.username}
            member={member === "new" ? null : member}
            self={self}
            onClose={onClose}
            onSaved={onSaved}
          />
        )}
      </DialogContent>
    </Dialog>
  )
}

function StaffForm({
  member,
  self,
  onClose,
  onSaved,
}: {
  member: StaffMember | null
  self: boolean
  onClose: () => void
  onSaved: (out: Outcome | null) => Promise<void>
}) {
  const [given, setGiven] = useState(member?.given ?? "")
  const [surname, setSurname] = useState(member?.surname ?? "")
  const [role, setRole] = useState<StaffRole>(member?.role ?? "teacher")
  const [accounts, setAccounts] = useState(member?.accounts ?? false)
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    try {
      if (member) {
        const body: Record<string, unknown> = {}
        if (given !== member.given) body.given = given
        if (surname !== member.surname) body.surname = surname
        if (role !== member.role) body.role = role
        if (accounts !== member.accounts) body.accounts = accounts
        if (Object.keys(body).length) await send("PATCH", `${ACCOUNTS}/staff/${member.username}`, body)
        onClose()
        await onSaved(null)
      } else {
        const out = await send<Outcome>("POST", `${ACCOUNTS}/staff`, { given, surname, role, accounts })
        onClose()
        await onSaved(out)
      }
    } catch (err) {
      toast.error(member ? "Couldn't save it" : "Couldn't add them", { description: errorText(err) })
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="grid gap-4">
      <DialogHeader>
        <DialogTitle>{member ? `Edit ${member.name}` : "Add staff"}</DialogTitle>
        <DialogDescription>
          {member
            ? "A new name changes how the account is shown, not its username."
            : "The username is made from the first given name and the surname, in plain letters: Ayşe Nur Kaya becomes ayse.kaya. You'll see the first password once."}
        </DialogDescription>
      </DialogHeader>
      <div className="grid grid-cols-2 gap-2">
        <div className="grid gap-1.5">
          <Label htmlFor="staff-given">Given names</Label>
          <Input id="staff-given" autoFocus value={given} onChange={(e) => setGiven(e.target.value)} />
        </div>
        <div className="grid gap-1.5">
          <Label htmlFor="staff-surname">Surname</Label>
          <Input id="staff-surname" value={surname} onChange={(e) => setSurname(e.target.value)} />
        </div>
      </div>
      <div className="grid gap-1.5">
        <Label>Role</Label>
        <SimpleSelect value={role} onChange={(v) => setRole(v as StaffRole)} options={ROLES} label="Role" />
      </div>
      <Label className="flex items-start gap-2 font-normal">
        <Checkbox
          checked={accounts}
          disabled={self && accounts}
          onCheckedChange={(on) => setAccounts(on === true)}
          className="mt-0.5"
        />
        <span>
          Account admin: imports student lists, edits students and manages staff here.
          {self && accounts && <span className="text-muted-foreground"> You can&apos;t take this from yourself.</span>}
        </span>
      </Label>
      <DialogFooter>
        <Button type="button" variant="outline" disabled={busy} onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={busy || !given.trim() || !surname.trim()}>
          {busy && <Spinner />} {member ? "Save" : "Add"}
        </Button>
      </DialogFooter>
    </form>
  )
}
