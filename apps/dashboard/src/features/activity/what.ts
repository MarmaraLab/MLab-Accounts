import { AppWindowIcon, GlobeIcon, LogInIcon, LogOutIcon, XIcon } from "lucide-react"

import type { ActivityKind } from "@/lib/api"

/** How an activity log entry reads. */
export const WHAT: Record<ActivityKind, { verb: string; icon: typeof GlobeIcon }> = {
  "sign-in": { verb: "oturum açtı", icon: LogInIcon },
  "sign-out": { verb: "oturum kapattı", icon: LogOutIcon },
  "app-open": { verb: "açtı", icon: AppWindowIcon },
  "app-close": { verb: "kapattı", icon: XIcon },
  web: { verb: "ziyaret etti", icon: GlobeIcon },
}
