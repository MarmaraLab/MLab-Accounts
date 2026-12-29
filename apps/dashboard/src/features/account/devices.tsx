"use client"

import { useState } from "react"
import useSWR from "swr"
import { toast } from "sonner"

import { send, type Device } from "@/lib/api"
import { ago } from "@/lib/format"
import { LoadError } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"

const PATH = "/account/devices"

/** Where one is signed in (ADR 0039). */
export function Devices() {
  const { data, error, mutate } = useSWR<{ devices: Device[] }>(PATH)
  const [busy, setBusy] = useState(false)

  async function signOut(path: string) {
    setBusy(true)
    try {
      await mutate(await send<{ devices: Device[] }>("DELETE", path), { revalidate: false })
    } catch (e) {
      toast.error("Çıkış yapılamadı", { description: e instanceof Error ? e.message : undefined })
      await mutate()
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="mt-8 max-w-2xl" aria-labelledby="devices">
      <div className="mb-3 flex min-h-8 flex-wrap items-center justify-between gap-2">
        <h2 id="devices" className="font-medium">
          Cihazlar
        </h2>
        {data && data.devices.length > 1 && (
          <Button size="sm" variant="outline" disabled={busy} onClick={() => void signOut(PATH)}>
            Diğer cihazlardan çık
          </Button>
        )}
      </div>
      {error ? (
        <LoadError error={error} />
      ) : !data ? (
        <Skeleton className="h-14 w-full" />
      ) : (
        <ul className="divide-y rounded-lg border">
          {data.devices.map((d) => (
            <li key={d.id} className="flex items-center justify-between gap-3 p-4">
              <div className="grid min-w-0 gap-1 text-sm">
                <span className="flex flex-wrap items-center gap-2 font-medium">
                  {d.label} {d.current && <Badge variant="secondary">Bu cihaz</Badge>}
                </span>
                <span className="text-muted-foreground">Son kullanım: {ago(d.usedAt)}</span>
              </div>
              {!d.current && (
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy}
                  aria-label={`${d.label}: çıkış yap`}
                  onClick={() => void signOut(`${PATH}/${encodeURIComponent(d.id)}`)}
                >
                  Çıkış yap
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
