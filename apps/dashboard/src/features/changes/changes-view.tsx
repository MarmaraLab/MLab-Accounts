"use client"

import useSWR from "swr"

import type { Change } from "@/lib/api"
import { formatTime } from "@/lib/format"
import { useMe } from "@/components/session"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"

export function ChangesView() {
  const me = useMe()
  const { data, error, isLoading } = useSWR<{ changes: Change[] }>(me.role === "admin" ? "/changes" : null)
  if (me.role !== "admin") return <PageHeader title="Changes" description="Only admins see the change record." />
  return (
    <>
      <PageHeader
        title="Changes"
        description="Everything changed from this dashboard or the server's command line, with who did it. Kept a year."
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
                <TableHead className="w-36">Time</TableHead>
                <TableHead>Who</TableHead>
                <TableHead>What</TableHead>
                <TableHead>Detail</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.changes.length === 0 && (
                <TableRow>
                  <TableCell colSpan={4} className="text-muted-foreground h-24 text-center">
                    Nothing changed yet.
                  </TableCell>
                </TableRow>
              )}
              {data.changes.map((c, i) => (
                <TableRow key={i}>
                  <TableCell className="text-muted-foreground tabular-nums">{formatTime(c.at)}</TableCell>
                  <TableCell className="font-medium">{c.by}</TableCell>
                  <TableCell>{c.action}</TableCell>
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
