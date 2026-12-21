"use client"

import { useState } from "react"
import useSWR from "swr"
import { MessageSquareTextIcon } from "lucide-react"

import type { Change, SentMessage } from "@/lib/api"
import { formatTime } from "@/lib/format"
import { actionLabel } from "@/lib/labels"
import { useMe } from "@/components/session"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Spinner } from "@/components/ui/spinner"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"

export function ChangesView() {
  const me = useMe()
  const { data, error, isLoading } = useSWR<{ changes: Change[] }>(me.role === "admin" ? "/changes" : null)
  const [message, setMessage] = useState<number | null>(null)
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
                  <TableCell className="text-muted-foreground">
                    {c.detail}
                    {c.message !== null && (
                      <Button
                        variant="ghost"
                        size="icon-xs"
                        className="ml-1 align-middle"
                        aria-label="Mesajı göster"
                        onClick={() => setMessage(c.message)}
                      >
                        <MessageSquareTextIcon />
                      </Button>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {message !== null && <MessageText id={message} onClose={() => setMessage(null)} />}
    </>
  )
}

/** A room message's text (ADR 0016): kept 7 days, then the entry no longer offers it. */
function MessageText({ id, onClose }: { id: number; onClose: () => void }) {
  const { data, error } = useSWR<SentMessage>(`/messages/${id}`)
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Mesaj</DialogTitle>
          {data && (
            <DialogDescription>
              {data.by} · {data.room} · {formatTime(data.at)}
            </DialogDescription>
          )}
        </DialogHeader>
        {error ? (
          <p className="text-destructive text-sm">{error instanceof Error ? error.message : String(error)}</p>
        ) : !data ? (
          <Spinner />
        ) : (
          <p className="text-sm break-words whitespace-pre-wrap">{data.text}</p>
        )}
      </DialogContent>
    </Dialog>
  )
}
