"use client"

import { useEffect, useState } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { PlusIcon, SearchIcon } from "lucide-react"

import { send, type Job, type Package } from "@/lib/api"
import { LoadError, TableSkeleton } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { ScrollArea } from "@/components/ui/scroll-area"

export function AddAppDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const { mutate } = useSWRConfig()
  const [text, setText] = useState("")
  const [query, setQuery] = useState("")

  useEffect(() => {
    const timer = setTimeout(() => setQuery(text.trim()), 300)
    return () => clearTimeout(timer)
  }, [text])

  const { data, error, isLoading } = useSWR<{ packages: Package[] }>(
    query.length >= 2 ? `/apps/search?q=${encodeURIComponent(query)}` : null,
  )

  async function add(pkg: Package) {
    try {
      const job = await send<Job>("POST", "/apps", { id: pkg.id })
      await mutate("/apps")
      toast.info(job.label, { description: "Kurulum dosyası indiriliyor." })
      onOpenChange(false)
    } catch (e) {
      toast.error("Eklenemedi", { description: e instanceof Error ? e.message : undefined })
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Uygulama ekle</DialogTitle>
          <DialogDescription>Büyük uygulamaları ders saatleri dışında ekleyin.</DialogDescription>
        </DialogHeader>
        <div className="relative">
          <SearchIcon className="text-muted-foreground absolute top-1/2 left-2.5 size-4 -translate-y-1/2" />
          <Input
            autoFocus
            placeholder="GIMP, Scratch, Python…"
            value={text}
            onChange={(e) => setText(e.target.value)}
            className="pl-8"
            aria-label="winget kataloğunda ara"
          />
        </div>
        <ScrollArea className="h-80">
          {query.length < 2 ? (
            <p className="text-muted-foreground p-2 text-sm">En az iki harf yazın.</p>
          ) : error ? (
            <LoadError error={error} />
          ) : isLoading || !data ? (
            <TableSkeleton rows={6} />
          ) : data.packages.length === 0 ? (
            <p className="text-muted-foreground p-2 text-sm">Sonuç yok.</p>
          ) : (
            <ul className="divide-y pr-3 text-sm">
              {data.packages.map((pkg) => (
                <li key={pkg.id} className="flex items-center gap-3 py-2">
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-medium">{pkg.name}</div>
                    <div className="text-muted-foreground truncate text-xs">
                      {pkg.id} · {pkg.latest}
                    </div>
                  </div>
                  {pkg.inCatalog ? (
                    <Badge variant="secondary">katalogda</Badge>
                  ) : (
                    <Button size="sm" variant="outline" onClick={() => add(pkg)}>
                      <PlusIcon /> Ekle
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </ScrollArea>
      </DialogContent>
    </Dialog>
  )
}
