import type { ReactNode } from "react"

import { AppShell } from "@/components/app-shell"
import { SessionGate } from "@/components/session"
import { SecondFactorGate } from "@/features/account/must-add"

export default function PanelLayout({ children }: { children: ReactNode }) {
  return (
    <SessionGate>
      <SecondFactorGate>
        <AppShell>{children}</AppShell>
      </SecondFactorGate>
    </SessionGate>
  )
}
