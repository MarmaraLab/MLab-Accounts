import type { ComponentProps } from "react"

import { cn } from "@/lib/utils"
import { Input } from "@/components/ui/input"

/** The 6 digits an authenticator app shows. */
export function CodeInput({ onCode, className, ...props }: ComponentProps<typeof Input> & { onCode: (digits: string) => void }) {
  return (
    <Input
      name="code"
      inputMode="numeric"
      autoComplete="one-time-code"
      required
      className={cn("h-11 text-center font-mono text-lg tracking-[0.4em]", className)}
      onChange={(e) => onCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
      {...props}
    />
  )
}
