"use client"

import { useEffect, type ComponentType, type ReactNode } from "react"
import Link from "next/link"
import { usePathname, useRouter } from "next/navigation"
import { useTheme } from "next-themes"
import useSWR from "swr"
import {
  AppWindowIcon,
  ChevronsUpDownIcon,
  DoorOpenIcon,
  FileUpIcon,
  GraduationCapIcon,
  HistoryIcon,
  LaptopIcon,
  LogOutIcon,
  MonitorIcon,
  MoonIcon,
  ScaleIcon,
  ScrollTextIcon,
  SunIcon,
  UsersIcon,
} from "lucide-react"

import { ACCOUNTS, type Me, type Review } from "@/lib/api"
import { useMe, useSignOut } from "@/components/session"
import { Avatar, AvatarFallback } from "@/components/ui/avatar"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { Separator } from "@/components/ui/separator"
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarInset,
  SidebarMenu,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarProvider,
  SidebarTrigger,
} from "@/components/ui/sidebar"

interface NavItem {
  href: string
  label: string
  icon: ComponentType
  show: (me: Me) => boolean
}

const lab = (me: Me) => me.role !== null
const labAdmin = (me: Me) => me.role === "admin"
const accounts = (me: Me) => me.accounts.on
const accountAdmin = (me: Me) => me.accounts.on && me.accounts.admin

const NAV: { label: string; items: NavItem[] }[] = [
  {
    label: "Lab PCs",
    items: [
      { href: "/", label: "PCs", icon: LaptopIcon, show: lab },
      { href: "/apps/", label: "Apps", icon: AppWindowIcon, show: lab },
      { href: "/activity/", label: "Activity", icon: ScrollTextIcon, show: lab },
      { href: "/rooms/", label: "Rooms", icon: DoorOpenIcon, show: lab },
      { href: "/changes/", label: "Changes", icon: HistoryIcon, show: labAdmin },
    ],
  },
  {
    label: "Accounts",
    items: [
      { href: "/accounts/", label: "Students", icon: GraduationCapIcon, show: accounts },
      { href: "/accounts/import/", label: "Import", icon: FileUpIcon, show: accountAdmin },
      { href: "/accounts/decisions/", label: "Decisions", icon: ScaleIcon, show: accountAdmin },
      { href: "/accounts/staff/", label: "Staff", icon: UsersIcon, show: accountAdmin },
      { href: "/accounts/history/", label: "History", icon: HistoryIcon, show: accountAdmin },
    ],
  },
]

export function AppShell({ children }: { children: ReactNode }) {
  const me = useMe()
  const raw = usePathname()
  const path = raw.endsWith("/") ? raw : `${raw}/`
  const router = useRouter()
  const groups = NAV.map((group) => ({ ...group, items: group.items.filter((item) => item.show(me)) })).filter(
    (group) => group.items.length > 0,
  )
  const items = groups.flatMap((group) => group.items)
  const current = items.find((item) => item.href === path)
  const home = items[0]?.href ?? "/"
  // Open decisions, for the badge: account admins only.
  const { data: reviews } = useSWR<{ reviews: Review[] }>(accountAdmin(me) ? `${ACCOUNTS}/reviews` : null, {
    refreshInterval: 60_000,
  })

  useEffect(() => {
    // A page this user doesn't get (an account admin without a lab PC role opening "/"): go to one they do.
    if (!current && home !== path) router.replace(home)
  }, [current, home, path, router])

  return (
    <SidebarProvider>
      <Sidebar collapsible="icon">
        <SidebarHeader>
          <SidebarMenu>
            <SidebarMenuItem>
              <SidebarMenuButton size="lg" render={<Link href={home} />}>
                <div className="bg-primary text-primary-foreground flex aspect-square size-8 items-center justify-center rounded-lg">
                  <MonitorIcon className="size-4" />
                </div>
                <div className="grid flex-1 text-left text-sm leading-tight">
                  <span className="truncate font-medium">MLab</span>
                  <span className="text-muted-foreground truncate text-xs">
                    {groups.map((group) => group.label).join(" · ")}
                  </span>
                </div>
              </SidebarMenuButton>
            </SidebarMenuItem>
          </SidebarMenu>
        </SidebarHeader>
        <SidebarContent>
          {groups.map((group) => (
            <SidebarGroup key={group.label}>
              {groups.length > 1 && <SidebarGroupLabel>{group.label}</SidebarGroupLabel>}
              <SidebarGroupContent>
                <SidebarMenu>
                  {group.items.map((item) => (
                    <SidebarMenuItem key={item.href}>
                      <SidebarMenuButton
                        render={<Link href={item.href} />}
                        isActive={item.href === current?.href}
                        tooltip={item.label}
                      >
                        <item.icon />
                        <span>{item.label}</span>
                      </SidebarMenuButton>
                      {item.href === "/accounts/decisions/" && !!reviews?.reviews.length && (
                        <SidebarMenuBadge>{reviews.reviews.length}</SidebarMenuBadge>
                      )}
                    </SidebarMenuItem>
                  ))}
                </SidebarMenu>
              </SidebarGroupContent>
            </SidebarGroup>
          ))}
        </SidebarContent>
        <SidebarFooter>
          <UserMenu />
        </SidebarFooter>
      </Sidebar>
      <SidebarInset className="min-w-0">
        <header className="flex h-12 shrink-0 items-center gap-2 border-b px-4">
          <SidebarTrigger className="-ml-1" />
          <Separator orientation="vertical" className="mr-2 data-[orientation=vertical]:h-4" />
          <h1 className="text-sm font-medium">{current?.label}</h1>
        </header>
        <div className="flex min-w-0 flex-1 flex-col gap-4 p-4 md:p-6">{current ? children : null}</div>
      </SidebarInset>
    </SidebarProvider>
  )
}

function UserMenu() {
  const me = useMe()
  const signOut = useSignOut()
  const { theme, setTheme } = useTheme()
  const initials = me.name
    .split(/\s+/)
    .map((part) => part[0])
    .join("")
    .slice(0, 2)
    .toLocaleUpperCase("tr")

  return (
    <SidebarMenu>
      <SidebarMenuItem>
        <DropdownMenu>
          <DropdownMenuTrigger render={<SidebarMenuButton size="lg" />}>
            <Avatar className="size-8 rounded-lg">
              <AvatarFallback className="rounded-lg">{initials}</AvatarFallback>
            </Avatar>
            <div className="grid flex-1 text-left text-sm leading-tight">
              <span className="truncate font-medium">{me.name}</span>
              <span className="text-muted-foreground truncate text-xs">
                {roleLabel(me)} · {me.account}
              </span>
            </div>
            <ChevronsUpDownIcon className="ml-auto size-4" />
          </DropdownMenuTrigger>
          <DropdownMenuContent side="top" align="start" className="min-w-56">
            <DropdownMenuGroup>
              <DropdownMenuLabel>Theme</DropdownMenuLabel>
              <DropdownMenuRadioGroup value={theme ?? "system"} onValueChange={(value) => setTheme(String(value))}>
                <DropdownMenuRadioItem value="system">
                  <MonitorIcon /> System
                </DropdownMenuRadioItem>
                <DropdownMenuRadioItem value="light">
                  <SunIcon /> Light
                </DropdownMenuRadioItem>
                <DropdownMenuRadioItem value="dark">
                  <MoonIcon /> Dark
                </DropdownMenuRadioItem>
              </DropdownMenuRadioGroup>
            </DropdownMenuGroup>
            <DropdownMenuSeparator />
            <DropdownMenuItem onClick={() => void signOut()}>
              <LogOutIcon /> Sign out
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </SidebarMenuItem>
    </SidebarMenu>
  )
}

function roleLabel(me: Me): string {
  const lab = me.role === "admin" ? "Admin" : me.role === "teacher" ? "Teacher" : null
  const accounts = me.accounts.admin ? "Account admin" : null
  return [lab, accounts].filter(Boolean).join(", ")
}
