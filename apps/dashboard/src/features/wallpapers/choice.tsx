"use client"

import { useState } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"

import { send, type Pc, type WallpaperScope, type Wallpapers } from "@/lib/api"
import { SimpleSelect } from "@/components/simple-select"

export const WALLPAPERS = "/wallpapers"
const NONE = "__none"

/** Picks the picture of a PC, a room, a kind of PC or all of them (ADR 0035). */
export function WallpaperChoice({ data, scope, target, label, none, className }: {
  data: Wallpapers
  scope: WallpaperScope
  target: string
  label: string
  /** What the choice of no picture says. */
  none: string
  className?: string
}) {
  const { mutate } = useSWRConfig()
  const [busy, setBusy] = useState(false)

  async function choose(value: string) {
    setBusy(true)
    try {
      await send("PUT", `${WALLPAPERS}/use`, { scope, target, picture: value === NONE ? null : value })
      await mutate(WALLPAPERS)
      toast.success("Kaydedildi")
    } catch (e) {
      toast.error("Kaydedilemedi", { description: e instanceof Error ? e.message : undefined })
    } finally {
      setBusy(false)
    }
  }

  return (
    <SimpleSelect
      className={className}
      label={label}
      disabled={busy}
      value={data.uses.find((u) => u.scope === scope && u.target === target)?.picture ?? NONE}
      onChange={(value) => void choose(value)}
      options={[{ value: NONE, label: none }, ...data.pictures.map((p) => ({ value: p.id, label: p.name }))]}
    />
  )
}

/** One PC's own, in its panel. With none of its own it says which one it gets anyway. */
export function PcWallpaper({ pc }: { pc: Pc }) {
  const { data } = useSWR<Wallpapers>(WALLPAPERS)
  if (!data || data.pictures.length === 0) return null
  const from = ([["room", pc.room], ["role", pc.role], ["all", ""]] as const)
    .map(([scope, target]) => data.uses.find((u) => u.scope === scope && u.target === target))
    .find((use) => use !== undefined)
  const name = data.pictures.find((p) => p.id === from?.picture)?.name
  const source = from && { room: "derslik", role: "tür", all: "tümü", pc: "" }[from.scope]
  return (
    <label className="grid gap-1.5 text-sm">
      <span className="text-muted-foreground">Duvar kağıdı</span>
      <WallpaperChoice data={data} scope="pc" target={pc.name} label="Duvar kağıdı" none={name ? `${name} (${source})` : "Seçilmedi"} className="w-full" />
    </label>
  )
}
