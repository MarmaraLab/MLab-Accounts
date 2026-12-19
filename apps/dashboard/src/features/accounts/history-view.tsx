"use client"

import useSWR from "swr"

import { ACCOUNTS, type HistoryItem } from "@/lib/api"
import { formatTime } from "@/lib/format"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"

export function HistoryView() {
  const { data, error, isLoading } = useSWR<{ history: HistoryItem[] }>(`${ACCOUNTS}/history?limit=500`)
  return (
    <>
      <PageHeader
        title="History"
        description="Every change to student and staff accounts, from this dashboard or the registry's command line, with who made it. Passwords are never recorded, only that one was reset."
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
                <TableHead>Account</TableHead>
                <TableHead>Detail</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.history.length === 0 && (
                <TableRow>
                  <TableCell colSpan={5} className="text-muted-foreground h-24 text-center">
                    Nothing changed yet.
                  </TableCell>
                </TableRow>
              )}
              {data.history.map((h, i) => (
                <TableRow key={i}>
                  <TableCell className="text-muted-foreground tabular-nums">{formatTime(h.at)}</TableCell>
                  <TableCell className="font-medium">{h.by ?? "—"}</TableCell>
                  <TableCell>{h.action}</TableCell>
                  <TableCell className="font-mono">{h.username ?? "—"}</TableCell>
                  <TableCell className="text-muted-foreground">{h.detail}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </>
  )
}
