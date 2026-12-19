"use client"

import { useState } from "react"
import useSWR, { useSWRConfig } from "swr"
import { toast } from "sonner"
import { CheckIcon, CircleAlertIcon, LoaderIcon, PlusIcon, RefreshCwIcon, Trash2Icon } from "lucide-react"

import { send, type CatalogApp, type Job } from "@/lib/api"
import { ago, formatTime, plural } from "@/lib/format"
import { useMe } from "@/components/session"
import { LoadError, PageHeader, TableSkeleton } from "@/components/states"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { AddAppDialog } from "./add-app-dialog"

interface AppsPage {
  apps: CatalogApp[]
  jobs: Job[]
}

export function AppsView() {
  const me = useMe()
  const admin = me.role === "admin"
  const { mutate } = useSWRConfig()
  const { data, error, isLoading } = useSWR<AppsPage>("/apps", {
    // Quick while the server downloads an installer, fairly quick while PCs install, slow otherwise.
    refreshInterval: (latest) =>
      latest?.jobs.some((j) => j.state === "queued" || j.state === "running")
        ? 2_000
        : latest?.apps.some((a) => a.installing > 0)
          ? 5_000
          : 15_000,
  })
  const [adding, setAdding] = useState(false)
  const [removing, setRemoving] = useState<CatalogApp | null>(null)

  async function refresh() {
    try {
      await send<Job>("POST", "/apps/refresh")
      await mutate("/apps")
    } catch (e) {
      toast.error("Couldn't refresh", { description: e instanceof Error ? e.message : undefined })
    }
  }

  async function remove(app: CatalogApp) {
    try {
      await send("DELETE", `/apps/${encodeURIComponent(app.id)}`)
      await mutate("/apps")
      toast.success(`${app.name} removed from the catalog`, { description: "PCs that have it keep it." })
    } catch (e) {
      toast.error("Couldn't remove it", { description: e instanceof Error ? e.message : undefined })
    }
    setRemoving(null)
  }

  return (
    <>
      <PageHeader
        title="Apps"
        description="Every lab PC installs these silently, with a hash-checked installer from winget's catalog (ADR 0007). Only free or school-licensed apps belong here."
      >
        {admin && (
          <>
            <Button variant="outline" onClick={refresh}>
              <RefreshCwIcon /> Refresh winget&apos;s list
            </Button>
            <Button onClick={() => setAdding(true)}>
              <PlusIcon /> Add app
            </Button>
          </>
        )}
      </PageHeader>
      {admin && data && data.jobs.length > 0 && <Jobs jobs={data.jobs} />}
      {error ? (
        <LoadError error={error} />
      ) : isLoading || !data ? (
        <TableSkeleton />
      ) : (
        <div className="rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>App</TableHead>
                <TableHead>Version</TableHead>
                <TableHead>Installed on</TableHead>
                <TableHead>Added</TableHead>
                {admin && <TableHead className="w-0" />}
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.apps.length === 0 && (
                <TableRow>
                  <TableCell colSpan={admin ? 5 : 4} className="text-muted-foreground h-24 text-center">
                    The catalog is empty.{admin && " Add an app from winget, or from a PC's installed apps."}
                  </TableCell>
                </TableRow>
              )}
              {data.apps.map((app) => (
                <TableRow key={app.id}>
                  <TableCell>
                    <div className="font-medium">{app.name}</div>
                    <div className="text-muted-foreground text-xs">
                      {app.id} · {app.type}
                    </div>
                  </TableCell>
                  <TableCell className="tabular-nums">{app.version}</TableCell>
                  <TableCell>
                    <Coverage app={app} />
                  </TableCell>
                  <TableCell className="text-muted-foreground">{ago(app.addedAt)}</TableCell>
                  {admin && (
                    <TableCell>
                      <Button variant="ghost" size="icon-sm" aria-label={`Remove ${app.name}`} onClick={() => setRemoving(app)}>
                        <Trash2Icon />
                      </Button>
                    </TableCell>
                  )}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      {admin && <AddAppDialog open={adding} onOpenChange={setAdding} />}
      <Dialog open={removing !== null} onOpenChange={(open) => !open && setRemoving(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Remove {removing?.name}?</DialogTitle>
            <DialogDescription>
              New PCs won&apos;t get it. PCs that already have it keep it: uninstalling isn&apos;t supported yet.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <DialogClose render={<Button variant="outline" />}>Cancel</DialogClose>
            <Button variant="destructive" onClick={() => removing && remove(removing)}>
              Remove
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}

function Coverage({ app }: { app: CatalogApp }) {
  const share = app.onPcs !== null && app.ofPcs ? app.onPcs / app.ofPcs : 0
  return (
    <div className="flex flex-col gap-1">
      {app.onPcs === null ? (
        <span className="text-muted-foreground">can&apos;t tell</span>
      ) : (
        <div className="flex items-center gap-2">
          <div className="bg-muted h-1.5 w-20 overflow-hidden rounded-full">
            <div className="bg-primary h-full rounded-full" style={{ width: `${Math.round(share * 100)}%` }} />
          </div>
          <span className="text-muted-foreground tabular-nums">
            {app.onPcs} / {app.ofPcs}
          </span>
        </div>
      )}
      {app.installing > 0 && (
        <span className="text-muted-foreground flex items-center gap-1 text-xs">
          <LoaderIcon className="size-3 animate-spin" />
          installing on {plural(app.installing, "PC")}
        </span>
      )}
      {app.failed > 0 && <Failed app={app} />}
    </div>
  )
}

function Failed({ app }: { app: CatalogApp }) {
  const line = (
    <span className="text-destructive flex items-center gap-1 text-xs">
      <CircleAlertIcon className="size-3" />
      failed on {plural(app.failed, "PC")}
    </span>
  )
  if (app.failures.length === 0) return line
  return (
    <Tooltip>
      <TooltipTrigger render={<span className="w-fit cursor-default" />}>{line}</TooltipTrigger>
      <TooltipContent className="max-w-sm flex-col items-start gap-1">
        {app.failures.map((f) => (
          <div key={f.pc}>
            {f.pc}: {f.error}
          </div>
        ))}
        <div className="opacity-70">Each PC tries again 15 minutes after it failed.</div>
      </TooltipContent>
    </Tooltip>
  )
}

function Jobs({ jobs }: { jobs: Job[] }) {
  return (
    <Card size="sm">
      <CardHeader>
        <CardTitle>Downloads</CardTitle>
        <CardDescription>One at a time. Each installer&apos;s SHA-256 must match winget&apos;s manifest.</CardDescription>
      </CardHeader>
      <CardContent>
        <ul className="flex flex-col gap-2 text-sm">
          {jobs.slice(0, 5).map((job) => (
            <li key={job.id} className="flex items-start gap-2">
              {job.state === "done" ? (
                <CheckIcon className="mt-0.5 size-4 text-emerald-600" />
              ) : job.state === "failed" ? (
                <CircleAlertIcon className="text-destructive mt-0.5 size-4" />
              ) : (
                <LoaderIcon className="mt-0.5 size-4 animate-spin" />
              )}
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-medium">{job.label}</span>
                  <Badge variant={job.state === "failed" ? "destructive" : "secondary"}>{job.state}</Badge>
                  <span className="text-muted-foreground text-xs">
                    {job.by} · {formatTime(job.started || null)}
                  </span>
                </div>
                {(job.message || job.lines.length > 0) && (
                  <p className="text-muted-foreground text-xs break-words">{job.message || job.lines[job.lines.length - 1]}</p>
                )}
              </div>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  )
}
