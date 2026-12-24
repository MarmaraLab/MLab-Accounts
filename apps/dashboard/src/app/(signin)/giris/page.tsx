import type { Metadata } from "next"

import { SignIn } from "@/features/signin/sign-in"

export const metadata: Metadata = { title: "MLab - Giriş" }

/** Not a page of the dashboard: deploy/web/nginx.conf serves it at Authelia's address (ADR 0024). */
export default function Page() {
  return <SignIn />
}
