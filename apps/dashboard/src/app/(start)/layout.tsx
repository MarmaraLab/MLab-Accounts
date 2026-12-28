import type { ReactNode } from "react"

import { SessionGate } from "@/components/session"
import { SecondFactorGate } from "@/features/account/must-add"

export default function StartLayout({ children }: { children: ReactNode }) {
  return (
    <SessionGate inside="/ana/">
      <SecondFactorGate>{children}</SecondFactorGate>
    </SessionGate>
  )
}
