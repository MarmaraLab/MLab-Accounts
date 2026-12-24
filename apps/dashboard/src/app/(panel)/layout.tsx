import type { ReactNode } from "react"

import { AppShell } from "@/components/app-shell"
import { SessionGate } from "@/components/session"

export default function PanelLayout({ children }: { children: ReactNode }) {
  return (
    <SessionGate>
      <AppShell>{children}</AppShell>
    </SessionGate>
  )
}
