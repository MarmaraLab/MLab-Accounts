"use client"

import { useState, type ReactNode } from "react"
import { useSWRConfig } from "swr"
import { ShieldCheckIcon } from "lucide-react"

import { useMe, useSignOut } from "@/components/session"
import { Button } from "@/components/ui/button"
import { Empty, EmptyContent, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty"
import { SecondFactorDialog } from "@/features/account/second-factor"

/** Where the school requires a second factor (MLAB_PCS_OIDC_MFA), whoever has none adds it before anything else. */
export function SecondFactorGate({ children }: { children: ReactNode }) {
  const me = useMe()
  const signOut = useSignOut()
  const { mutate } = useSWRConfig()
  const [open, setOpen] = useState(false)
  if (!me.mustAddSecondFactor) return children
  return (
    <div className="flex min-h-svh items-center justify-center p-6">
      <Empty className="max-w-md border">
        <EmptyHeader>
          <EmptyMedia variant="icon">
            <ShieldCheckIcon />
          </EmptyMedia>
          <EmptyTitle>Doğrulama kodu gerekli</EmptyTitle>
          <EmptyDescription>Telefonunuzdaki doğrulama uygulamasını ekleyin.</EmptyDescription>
        </EmptyHeader>
        <EmptyContent className="flex-row flex-wrap justify-center gap-2">
          <Button onClick={() => setOpen(true)}>Ekle</Button>
          <Button variant="outline" onClick={() => void signOut()}>
            Çıkış yap
          </Button>
        </EmptyContent>
      </Empty>
      <SecondFactorDialog open={open} on={false} onClose={() => setOpen(false)} onChanged={() => void mutate("/me")} />
    </div>
  )
}
