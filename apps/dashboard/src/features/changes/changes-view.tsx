"use client"

import useSWR from "swr"

import type { Change } from "@/lib/api"
import { formatTime } from "@/lib/format"
import { actionLabel } from "@/lib/labels"
import { useMe } from "@/components/session"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"

export function ChangesView() {
  const me = useMe()
  const { data, error, isLoading } = useSWR<{ changes: Change[] }>(me.role === "admin" ? "/changes" : null)
  if (me.role !== "admin") return <PageHeader title="Değişiklikler" />
  return (
    <>
      <PageHeader
        title="Değişiklikler"
      />
      {error ? (
        <LoadError error={error} />
      ) : isLoading || !data ? (
        <TableSkeleton />
      ) : (
        <div className="rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-36">Zaman</TableHead>
                <TableHead>Kim</TableHead>
                <TableHead>Ne</TableHead>
                <TableHead>Ayrıntı</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.changes.length === 0 && (
                <TableRow>
                  <TableCell colSpan={4} className="text-muted-foreground h-24 text-center">
                    Henüz değişiklik yok.
                  </TableCell>
                </TableRow>
              )}
              {data.changes.map((c, i) => (
                <TableRow key={i}>
                  <TableCell className="text-muted-foreground tabular-nums">{formatTime(c.at)}</TableCell>
                  <TableCell className="font-medium">{c.by}</TableCell>
                  <TableCell>{actionLabel(c.action)}</TableCell>
                  <TableCell className="text-muted-foreground">{c.detail}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </>
  )
}
