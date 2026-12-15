import type { Metadata } from "next"
import { Geist } from "next/font/google"
import "./globals.css"

import { cn } from "@/lib/utils"
import { AppShell } from "@/components/app-shell"
import { Providers } from "@/components/providers"
import { SessionGate } from "@/components/session"

// latin-ext has Turkish letters: ç ğ ı İ ö ş ü.
const geist = Geist({ subsets: ["latin", "latin-ext"], variable: "--font-sans" })

export const metadata: Metadata = {
  title: "MLab · Lab PCs",
  description: "Lab PC dashboard",
}

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={cn("font-sans", geist.variable)} suppressHydrationWarning>
      <body>
        <Providers>
          <SessionGate>
            <AppShell>{children}</AppShell>
          </SessionGate>
        </Providers>
      </body>
    </html>
  )
}
