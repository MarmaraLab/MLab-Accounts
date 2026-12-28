"use client"

import { useRef, useState } from "react"
import Image from "next/image"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { Trash2Icon, UploadIcon } from "lucide-react"

import { addWallpaper, send, wallpaperUrl, type Wallpaper, type WallpaperScope, type Wallpapers } from "@/lib/api"
import { formatSize, formatTime } from "@/lib/format"
import { useMe } from "@/components/session"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Confirm } from "@/features/accounts/shared"
import { WALLPAPERS, WallpaperChoice } from "./choice"
import { wallpaperJpeg } from "./picture"

const PLACES: { scope: WallpaperScope; target: string; label: string }[] = [
  { scope: "all", target: "", label: "Tüm bilgisayarlar" },
  { scope: "role", target: "lab", label: "Lab bilgisayarları" },
  { scope: "role", target: "general", label: "Genel bilgisayarlar" },
  { scope: "role", target: "teacher", label: "Öğretmen bilgisayarları" },
]

/** Pictures for PCs' desktops, and who gets which (ADR 0035). The lower a row, the closer it is: the closest one counts. */
export function WallpapersView() {
  const me = useMe()
  const admin = me.role === "admin"
  const { mutate } = useSWRConfig()
  const { data, error, isLoading } = useSWR<Wallpapers>(admin ? WALLPAPERS : null)
  const [busy, setBusy] = useState(false)
  const [removing, setRemoving] = useState<Wallpaper | null>(null)
  const input = useRef<HTMLInputElement>(null)

  async function add(files: File[]) {
    setBusy(true)
    for (const file of files) {
      try {
        const picture = await addWallpaper(file.name, await wallpaperJpeg(file).catch(() => Promise.reject(new Error("Bu resim açılamıyor."))))
        toast.success(`${picture.name} eklendi`)
      } catch (e) {
        toast.error(`${file.name} eklenemedi`, { description: e instanceof Error ? e.message : undefined })
      }
    }
    await mutate(WALLPAPERS)
    setBusy(false)
  }

  async function remove(picture: Wallpaper) {
    try {
      await send("DELETE", `${WALLPAPERS}/${picture.id}`)
      await mutate(WALLPAPERS)
      toast.success(`${picture.name} silindi`)
    } catch (e) {
      toast.error("Silinemedi", { description: e instanceof Error ? e.message : undefined })
    }
  }

  if (!admin) return <PageHeader title="Duvar kağıtları" />
  const places = [
    ...PLACES,
    ...me.rooms.map((room) => ({ scope: "room" as const, target: room, label: room })),
    ...(data?.uses ?? []).filter((u) => u.scope === "pc").map((u) => ({ scope: "pc" as const, target: u.target, label: u.target })),
  ]
  const used = data?.uses.filter((u) => u.picture === removing?.id).length ?? 0
  return (
    <>
      <PageHeader title="Duvar kağıtları">
        <Button disabled={busy || !data} onClick={() => input.current?.click()}>
          {busy ? <Spinner /> : <UploadIcon />} Resim ekle
        </Button>
        <input
          ref={input}
          type="file"
          accept="image/*"
          multiple
          hidden
          aria-label="Resim seç"
          onChange={(e) => {
            const files = [...(e.target.files ?? [])]
            e.target.value = ""
            if (files.length) void add(files)
          }}
        />
      </PageHeader>
      {error ? (
        <LoadError error={error} />
      ) : isLoading || !data ? (
        <TableSkeleton />
      ) : data.pictures.length === 0 ? (
        <p className="text-muted-foreground rounded-lg border p-8 text-center text-sm">Resim yok.</p>
      ) : (
        <>
          <ul className="grid grid-cols-[repeat(auto-fill,minmax(13rem,1fr))] gap-4">
            {data.pictures.map((picture) => (
              <li key={picture.id} className="overflow-hidden rounded-lg border">
                <Image
                  src={wallpaperUrl(picture.id)}
                  alt=""
                  width={416}
                  height={234}
                  unoptimized
                  className="bg-muted aspect-video w-full object-cover"
                />
                <div className="flex items-center gap-2 py-1.5 pr-1.5 pl-3">
                  <div className="min-w-0 flex-1">
                    <div className="truncate text-sm font-medium" title={picture.name}>
                      {picture.name}
                    </div>
                    <div className="text-muted-foreground text-xs" title={`${formatTime(picture.addedAt)}, ${picture.by}`}>
                      {formatSize(picture.size)}
                    </div>
                  </div>
                  <Button variant="ghost" size="icon-sm" aria-label={`${picture.name} sil`} onClick={() => setRemoving(picture)}>
                    <Trash2Icon />
                  </Button>
                </div>
              </li>
            ))}
          </ul>
          <div className="rounded-lg border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Nerede</TableHead>
                  <TableHead>Duvar kağıdı</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {places.map(({ scope, target, label }) => (
                  <TableRow key={`${scope} ${target}`}>
                    <TableCell className="font-medium">{label}</TableCell>
                    <TableCell>
                      <WallpaperChoice data={data} scope={scope} target={target} label={label} none="Seçilmedi" className="w-64 max-w-full" />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </>
      )}
      <Confirm
        open={removing !== null}
        onOpenChange={(open) => !open && setRemoving(null)}
        title={`${removing?.name ?? "Resim"} silinsin mi?`}
        description={used ? `${used} yerde kullanılıyor.` : "Kullanılmıyor."}
        action="Sil"
        destructive
        onConfirm={async () => {
          if (removing) await remove(removing)
        }}
      />
    </>
  )
}
