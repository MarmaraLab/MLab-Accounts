"use client"

import { useState } from "react"
import { useSWRConfig } from "swr"
import { toast } from "sonner"
import { Trash2Icon } from "lucide-react"

import { send, type Flag } from "@/lib/api"
import { formatTime } from "@/lib/format"
import { useMe } from "@/components/session"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Button } from "@/components/ui/button"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Confirm } from "@/features/accounts/shared"
import { FlagMark, FlagsDialog, StudentName, useFlags } from "./flags"

/** Every student with something flagged, the last one first (ADR 0027). */
export function FlagsView() {
  const me = useMe()
  const { students, error } = useFlags()
  const { mutate } = useSWRConfig()
  const [open, setOpen] = useState<string | null>(null)
  const [clearing, setClearing] = useState(false)

  return (
    <>
      <PageHeader title="Takip">
        {me.role === "admin" && !!students?.length && (
          <Button variant="outline" onClick={() => setClearing(true)}>
            <Trash2Icon /> Tümünü sil
          </Button>
        )}
      </PageHeader>
      {error ? (
        <LoadError error={error} />
      ) : !students ? (
        <TableSkeleton />
      ) : (
        <div className="rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Ad Soyad</TableHead>
                <TableHead>Kullanıcı adı</TableHead>
                <TableHead>Kayıt</TableHead>
                <TableHead>Son kayıt</TableHead>
                <TableHead>Eklenme</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {students.length === 0 && (
                <TableRow>
                  <TableCell colSpan={5} className="text-muted-foreground h-24 text-center">
                    İşaretli öğrenci yok.
                  </TableCell>
                </TableRow>
              )}
              {students.map((s) => (
                <TableRow key={s.account} className="cursor-pointer" onClick={() => setOpen(s.account)}>
                  <TableCell className="font-medium">
                    <StudentName account={s.account} />
                  </TableCell>
                  <TableCell className="font-mono">{s.account}</TableCell>
                  <TableCell>
                    <FlagMark entries={s.entries} />
                  </TableCell>
                  <TableCell className="max-w-xs truncate">{summary(s.entries[0])}</TableCell>
                  <TableCell className="text-muted-foreground tabular-nums">{formatTime(s.entries[0].at)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      <FlagsDialog account={open} onClose={() => setOpen(null)} />
      <Confirm
        open={clearing}
        onOpenChange={setClearing}
        title="Tüm öğrencilerin kayıtları silinsin mi?"
        description={`${students?.length ?? 0} öğrencinin kayıtları silinir. Geri alınamaz.`}
        action="Tümünü sil"
        destructive
        onConfirm={async () => {
          try {
            await send("DELETE", "/flags")
            toast.success("Kayıtlar silindi")
          } catch (e) {
            toast.error("Silinemedi", { description: e instanceof Error ? e.message : undefined })
          }
          await mutate("/flags")
        }}
      />
    </>
  )
}

const summary = (f: Flag) => [f.seen?.name, f.note].filter(Boolean).join(" · ")
