"use client"

import useSWR from "swr"

import { ACCOUNTS, type HistoryItem } from "@/lib/api"
import { formatTime } from "@/lib/format"
import { actionLabel } from "@/lib/labels"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"

export function HistoryView() {
  const { data, error, isLoading } = useSWR<{ history: HistoryItem[] }>(`${ACCOUNTS}/history?limit=500`)
  return (
    <>
      <PageHeader title="Geçmiş" />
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
                <TableHead>Hesap</TableHead>
                <TableHead>Ayrıntı</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.history.length === 0 && (
                <TableRow>
                  <TableCell colSpan={5} className="text-muted-foreground h-24 text-center">
                    Henüz değişiklik yok.
                  </TableCell>
                </TableRow>
              )}
              {data.history.map((h, i) => (
                <TableRow key={i}>
                  <TableCell className="text-muted-foreground tabular-nums">{formatTime(h.at)}</TableCell>
                  <TableCell className="font-medium">{h.by ?? "—"}</TableCell>
                  <TableCell>{actionLabel(h.action)}</TableCell>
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
