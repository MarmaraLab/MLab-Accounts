import { photoUrl } from "@/lib/api"
import { cn } from "@/lib/utils"
import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar"

/** Someone's photo, or their initials. `photo`: when it was set, or nothing if they have none. */
export function PersonAvatar(props: { account: string; name: string; photo?: string | null; className?: string }) {
  const initials = props.name
    .split(/\s+/)
    .map((part) => part[0])
    .join("")
    .slice(0, 2)
    .toLocaleUpperCase("tr")
  return (
    <Avatar className={cn("size-8 rounded-lg after:rounded-lg", props.className)}>
      {props.photo && <AvatarImage src={photoUrl(props.account, props.photo)} alt="" className="rounded-lg" />}
      <AvatarFallback className="rounded-lg">{initials}</AvatarFallback>
    </Avatar>
  )
}
