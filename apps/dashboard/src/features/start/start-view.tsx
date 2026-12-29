"use client"

import { useState } from "react"
import Image from "next/image"
import useSWR from "swr"
import { toast } from "sonner"
import { CheckIcon, ChevronLeftIcon, ChevronRightIcon, CircleUserRoundIcon, LogOutIcon, PencilIcon, PinIcon, PinOffIcon, XIcon } from "lucide-react"

import logo from "@/app/icon.svg"
import { send, type StartApp, type StartPage } from "@/lib/api"
import { cn } from "@/lib/utils"
import { PersonAvatar } from "@/components/person-avatar"
import { useMe, useSignOut } from "@/components/session"
import { LoadError, TableSkeleton } from "@/components/states"
import { ThemeItems } from "@/components/theme-items"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { ICONS } from "@/features/start/icons"

const PATH = "/start-page"

/** The apps this account may open, the pinned ones on top (ADR 0037). */
export function StartView() {
  const { data, error, mutate } = useSWR<StartPage>(PATH)
  const [editing, setEditing] = useState(false)

  /** Shown at once, and taken back if the server refuses. */
  async function pin(pins: string[]) {
    if (!data) return
    try {
      await mutate(send<StartPage>("PUT", `${PATH}/pins`, { pins }), { optimisticData: { ...data, pins }, revalidate: false })
    } catch (e) {
      toast.error("Kaydedilemedi", { description: e instanceof Error ? e.message : undefined })
    }
  }

  const pins = data?.pins ?? []
  const pinned = pins.flatMap((id) => data?.apps.find((app) => app.id === id) ?? [])

  function move(index: number, by: -1 | 1) {
    const next = [...pins]
    ;[next[index], next[index + by]] = [next[index + by], next[index]]
    void pin(next)
  }

  return (
    <div className="flex min-h-svh flex-col">
      <header className="flex h-14 shrink-0 items-center gap-3 border-b px-4 sm:px-6">
        <Image src={logo} alt="" className="size-8 rounded-lg" />
        <h1 className="flex-1 font-medium">MLab</h1>
        <UserMenu account={data?.account} />
      </header>
      <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-8 p-4 sm:p-6 lg:py-10">
        {!data ? (
          error ? (
            <LoadError error={error} />
          ) : (
            <TableSkeleton rows={4} />
          )
        ) : (
          <>
            {pinned.length > 0 && (
              <section aria-label="Sabitlenenler" className="flex flex-col gap-3">
                <div className="flex h-7 items-center justify-between">
                  <h2 className="text-muted-foreground text-sm">Sabitlenenler</h2>
                  <Button size="sm" variant="ghost" onClick={() => setEditing(!editing)}>
                    {editing ? <CheckIcon /> : <PencilIcon />} {editing ? "Bitti" : "Düzenle"}
                  </Button>
                </div>
                <ul className="grid grid-cols-3 gap-3 sm:grid-cols-5 sm:gap-4">
                  {pinned.map((app, index) => (
                    <li key={app.id} className="min-w-0">
                      {editing ? (
                        <div className={cn(TILE, "border-dashed")}>
                          <AppIcon app={app} large />
                          <span className="w-full truncate text-center text-sm">{app.title}</span>
                          <Button
                            size="icon-xs"
                            variant="secondary"
                            className="absolute top-1 right-1"
                            aria-label={`${app.title}: kaldır`}
                            onClick={() => void pin(pins.filter((id) => id !== app.id))}
                          >
                            <XIcon />
                          </Button>
                          {index > 0 && (
                            <Button
                              size="icon-xs"
                              variant="secondary"
                              className="absolute top-1/2 left-1 -translate-y-1/2"
                              aria-label={`${app.title}: sola`}
                              onClick={() => move(index, -1)}
                            >
                              <ChevronLeftIcon />
                            </Button>
                          )}
                          {index < pinned.length - 1 && (
                            <Button
                              size="icon-xs"
                              variant="secondary"
                              className="absolute top-1/2 right-1 -translate-y-1/2"
                              aria-label={`${app.title}: sağa`}
                              onClick={() => move(index, 1)}
                            >
                              <ChevronRightIcon />
                            </Button>
                          )}
                        </div>
                      ) : (
                        <a href={app.url} className={cn(TILE, LINK)}>
                          <AppIcon app={app} large />
                          <span className="w-full truncate text-center text-sm">{app.title}</span>
                        </a>
                      )}
                    </li>
                  ))}
                </ul>
              </section>
            )}
            <section aria-label="Uygulamalar" className="flex flex-col gap-3">
              <h2 className="text-muted-foreground flex h-7 items-center text-sm">Uygulamalar</h2>
              <ul className="divide-y rounded-xl border">
                {data.apps.map((app) => {
                  const on = pins.includes(app.id)
                  return (
                    <li key={app.id} className="flex items-center gap-1 p-1.5">
                      <a href={app.url} className={cn("flex min-w-0 flex-1 items-center gap-3 rounded-lg p-1.5", LINK)}>
                        <AppIcon app={app} />
                        <span className="truncate font-medium">{app.title}</span>
                      </a>
                      <Button
                        size="icon"
                        variant="ghost"
                        className={cn(!on && "text-muted-foreground")}
                        aria-label={on ? `${app.title}: sabitlemeyi kaldır` : `${app.title}: sabitle`}
                        title={on ? "Sabitlemeyi kaldır" : "Sabitle"}
                        onClick={() => void pin(on ? pins.filter((id) => id !== app.id) : [...pins, app.id])}
                      >
                        {on ? <PinOffIcon /> : <PinIcon />}
                      </Button>
                    </li>
                  )
                })}
              </ul>
            </section>
          </>
        )}
      </main>
    </div>
  )
}

const TILE = "bg-card relative flex aspect-square flex-col items-center justify-center gap-2 rounded-xl border p-2"
const LINK = "hover:bg-muted focus-visible:ring-ring/50 outline-none transition-colors focus-visible:ring-3"

function AppIcon({ app, large }: { app: StartApp; large?: boolean }) {
  const Icon = Object.hasOwn(ICONS, app.icon) ? ICONS[app.icon] : null
  return (
    <span
      aria-hidden
      className={cn(
        "bg-primary/10 text-primary flex shrink-0 items-center justify-center rounded-lg font-semibold",
        large ? "size-12 text-xl [&_svg]:size-6" : "size-9 [&_svg]:size-5",
      )}
    >
      {Icon ? <Icon /> : [...app.title][0]?.toLocaleUpperCase("tr")}
    </span>
  )
}

function UserMenu({ account }: { account?: string | null }) {
  const me = useMe()
  const signOut = useSignOut()
  return (
    <DropdownMenu>
      <DropdownMenuTrigger render={<Button variant="ghost" className="h-10 gap-2 px-2" aria-label={me.name} />}>
        <span className="hidden max-w-48 truncate sm:inline">{me.name}</span>
        <PersonAvatar account={me.account} name={me.name} photo={me.photo} />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-48">
        <ThemeItems />
        <DropdownMenuSeparator />
        {account && (
          <DropdownMenuItem render={<a href={account} />}>
            <CircleUserRoundIcon /> Hesabım
          </DropdownMenuItem>
        )}
        <DropdownMenuItem onClick={() => void signOut()}>
          <LogOutIcon /> Çıkış yap
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
