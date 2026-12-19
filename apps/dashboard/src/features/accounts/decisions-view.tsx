"use client"

import { useState } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"

import { ACCOUNTS, send, type Outcome, type Review } from "@/lib/api"
import { LoadError, TableSkeleton } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Empty, EmptyHeader, EmptyTitle } from "@/components/ui/empty"
import { PasswordsDialog, errorText, outcomeSummary, schoolYear } from "@/features/accounts/shared"

type Decision = "same" | "new" | "dismiss"

/** Rows an import couldn't settle alone: the Import page's Decisions tab. */
export function Decisions() {
  const { mutate } = useSWRConfig()
  const { data, error, isLoading } = useSWR<{ reviews: Review[] }>(`${ACCOUNTS}/reviews`)
  const [busy, setBusy] = useState<number | null>(null)
  const [outcome, setOutcome] = useState<Outcome | null>(null)

  async function decide(review: Review, decision: Decision) {
    setBusy(review.id)
    try {
      const out = await send<Outcome>("POST", `${ACCOUNTS}/reviews/${review.id}`, { decision })
      await mutate((key) => typeof key === "string" && key.startsWith(ACCOUNTS))
      if (out.passwords.length) setOutcome(out)
      else toast.success(decision === "dismiss" ? "Yok sayıldı" : outcomeSummary(out).join(". ") || "Tamam")
    } catch (e) {
      toast.error("Yapılamadı", { description: errorText(e) })
    } finally {
      setBusy(null)
    }
  }

  return (
    <>
      {error ? (
        <LoadError error={error} />
      ) : isLoading || !data ? (
        <TableSkeleton rows={3} />
      ) : data.reviews.length === 0 ? (
        <Empty className="border">
          <EmptyHeader>
            <EmptyTitle>Karar bekleyen yok</EmptyTitle>
          </EmptyHeader>
        </Empty>
      ) : (
        <div className="grid gap-3 lg:grid-cols-2">
          {data.reviews.map((r) => (
            <Card key={r.id}>
              <CardHeader>
                <CardTitle>
                  {r.name} <span className="text-muted-foreground font-normal">· {r.class}</span>
                </CardTitle>
                <CardDescription>
                  {schoolYear(r.year)}: {r.reason}
                </CardDescription>
                <CardAction>
                  <Badge variant="outline">#{r.id}</Badge>
                </CardAction>
              </CardHeader>
              <CardContent className="grid gap-3 text-sm">
                {r.existing && (
                  <div className="bg-muted/50 rounded-md border p-2">
                    <span className="text-muted-foreground">Bu numaradaki hesap: </span>
                    <span className="font-medium">{r.existing.name}</span>{" "}
                    <span className="font-mono">{r.existing.username}</span>
                    {r.existing.status !== "active" && <span className="text-muted-foreground"> (devre dışı)</span>}
                  </div>
                )}
                <div className="flex flex-wrap gap-2">
                  {r.existing && (
                    <Button size="sm" disabled={busy !== null} onClick={() => void decide(r, "same")}>
                      Aynı öğrenci
                    </Button>
                  )}
                  <Button size="sm" variant="outline" disabled={busy !== null} onClick={() => void decide(r, "new")}>
                    Yeni öğrenci
                  </Button>
                  <Button size="sm" variant="ghost" disabled={busy !== null} onClick={() => void decide(r, "dismiss")}>
                    Satırı yok say
                  </Button>
                </div>
                <p className="text-muted-foreground text-xs">
                  {r.existing ? (
                    <>
                      Aynı öğrenci: hesabın adı ve sınıfı güncellenir. Yeni öğrenci: yeni hesap açılır
                      {r.existing.status === "active" ? `, ${r.existing.username} devre dışı kalır` : ""}.
                    </>
                  ) : (
                    <>Yeni öğrenci: bu satır için hesap açılır.</>
                  )}
                </p>
              </CardContent>
            </Card>
          ))}
        </div>
      )}
      <PasswordsDialog outcome={outcome} title="Yeni hesap" onClose={() => setOutcome(null)} />
    </>
  )
}
