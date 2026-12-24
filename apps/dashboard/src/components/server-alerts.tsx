"use client"

import { HardDriveIcon } from "lucide-react"
import useSWR from "swr"

import type { RaidArray, RaidDisk } from "@/lib/api"
import { useMe } from "@/components/session"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"

const TITLES: Record<Exclude<RaidArray["state"], "ok">, string> = {
  degraded: "Sunucuda bir disk bozuldu",
  rebuilding: "Sunucunun yeni diski hazırlanıyor",
  failed: "Sunucunun diskleri çalışmıyor",
}

const diskText = (disk: RaidDisk) =>
  [disk.name, disk.model, disk.serial && `seri no ${disk.serial}`].filter(Boolean).join(", ")

/** A failed disk in the server (ADR 0021): on every page, for admins, until it's replaced. */
export function ServerAlerts() {
  const admin = useMe().role === "admin"
  const { data } = useSWR<{ raid: RaidArray[] }>(admin ? "/server" : null, { refreshInterval: 60_000 })
  return data?.raid.map(
    (array) =>
      array.state !== "ok" && (
        <Alert key={array.name} variant="destructive">
          <HardDriveIcon />
          <AlertTitle>
            {TITLES[array.state]}
            {array.progress !== null && `: %${array.progress}`}
          </AlertTitle>
          <AlertDescription>
            {array.state !== "failed" && array.spare === 0 && <p>Bir disk daha bozulursa bütün dosyalar kaybolur.</p>}
            {array.broken.length > 0 && <p>Bozuk disk: {array.broken.map(diskText).join("; ")}</p>}
            {array.working.length > 0 && <p>Çalışan diskler, çıkarmayın: {array.working.map(diskText).join("; ")}</p>}
          </AlertDescription>
        </Alert>
      ),
  )
}
