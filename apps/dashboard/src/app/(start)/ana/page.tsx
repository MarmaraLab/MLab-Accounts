import type { Metadata } from "next"

import { StartView } from "@/features/start/start-view"

export const metadata: Metadata = { title: "MLab", description: "MLab uygulamaları" }

/** The start page (ADR 0037): here inside the school, and at / of an address of its own outside. */
export default function Page() {
  return <StartView />
}
