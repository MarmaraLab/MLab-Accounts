import type { Metadata } from "next"
import { Geist } from "next/font/google"
import "./globals.css"

import { cn } from "@/lib/utils"
import { Providers } from "@/components/providers"

// latin-ext has Turkish letters: ç ğ ı İ ö ş ü.
const geist = Geist({ subsets: ["latin", "latin-ext"], variable: "--font-sans" })

export const metadata: Metadata = {
  title: "MLab",
  description: "MLab yönetim paneli",
}

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="tr" className={cn("font-sans", geist.variable)} suppressHydrationWarning>
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  )
}
