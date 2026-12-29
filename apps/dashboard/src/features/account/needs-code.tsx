"use client"

import { useState, type FormEvent } from "react"
import Link from "next/link"
import { KeyRoundIcon } from "lucide-react"
import useSWR, { useSWRConfig } from "swr"

import { send, signInAgain, type Me, type OwnAccount } from "@/lib/api"
import { Button, buttonVariants } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { Spinner } from "@/components/ui/spinner"
import { CodeField, PasswordField, useRequest } from "@/features/account/second-factor"

/** Instead of what takes a code given in the last hours (ADR 0039): asks for it in place. */
export function NeedsCode({ onDone }: { onDone?: () => void }) {
  const { data } = useSWR<OwnAccount>("/account")
  const { mutate } = useSWRConfig()
  const [password, setPassword] = useState("")
  const [code, setCode] = useState("")
  const { busy, error, run } = useRequest()

  if (!data) return <Skeleton className="h-9 w-full" />
  const withKey = !!data.passkeys?.length && (
    <Button type="button" variant="outline" className="self-start" onClick={signInAgain}>
      <KeyRoundIcon /> Geçiş anahtarıyla gir
    </Button>
  )
  if (!data.secondFactor)
    return (
      withKey || (
        <div className="flex flex-col items-start gap-3 text-sm">
          <p>Önce doğrulama kodunu açın.</p>
          <Link href="/account/" className={buttonVariants({ size: "sm", variant: "outline" })}>
            Hesabım
          </Link>
        </div>
      )
    )

  function submit(e: FormEvent) {
    e.preventDefault()
    void run(async () => {
      await mutate("/me", await send<Me>("POST", "/account/code", { password, code }), { revalidate: false })
      onDone?.()
    })
  }

  return (
    <form onSubmit={submit} className="flex max-w-xs flex-col gap-4">
      <PasswordField value={password} onChange={setPassword} />
      <CodeField value={code} onChange={setCode} />
      <p role="alert" className="text-destructive text-sm empty:hidden">
        {error}
      </p>
      <Button type="submit" disabled={busy} className="self-start">
        {busy && <Spinner />}
        Doğrula
      </Button>
      {withKey}
    </form>
  )
}
