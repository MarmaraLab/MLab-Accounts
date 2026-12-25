import type { Metadata } from "next"
// From a package, not next/font/google: that downloads it in every build. It has latin-ext, for Turkish letters.
import "@fontsource-variable/geist"
import "./globals.css"

import { Providers } from "@/components/providers"

export const metadata: Metadata = {
  title: "MLab",
  description: "MLab yönetim paneli",
}

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="tr" className="font-sans" suppressHydrationWarning>
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  )
}
