"use client"

import type { ReactNode } from "react"
import { ThemeProvider } from "next-themes"
import { SWRConfig } from "swr"

import { fetcher } from "@/lib/api"
import { Toaster } from "@/components/ui/sonner"
import { TooltipProvider } from "@/components/ui/tooltip"

export function Providers({ children }: { children: ReactNode }) {
  return (
    <ThemeProvider attribute="class" defaultTheme="system" enableSystem disableTransitionOnChange>
      <SWRConfig value={{ fetcher, shouldRetryOnError: false }}>
        <TooltipProvider>
          {children}
          <Toaster richColors position="bottom-right" />
        </TooltipProvider>
      </SWRConfig>
    </ThemeProvider>
  )
}
