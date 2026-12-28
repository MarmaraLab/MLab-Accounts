"use client"

import { useEffect, useSyncExternalStore, type ComponentType, type ReactNode } from "react"
import Image from "next/image"
import Link from "next/link"
import { usePathname, useRouter } from "next/navigation"
import { useTheme } from "next-themes"
import useSWR from "swr"
import {
  AppWindowIcon,
  CalendarSyncIcon,
  ChevronsUpDownIcon,
  CircleUserRoundIcon,
  DoorOpenIcon,
  DownloadIcon,
  ExternalLinkIcon,
  FileUpIcon,
  FlagIcon,
  FolderDownIcon,
  GraduationCapIcon,
  HistoryIcon,
  ImageIcon,
  LaptopIcon,
  MonitorPlayIcon,
  LogOutIcon,
  MonitorIcon,
  MoonIcon,
  RefreshCwIcon,
  RocketIcon,
  ScrollTextIcon,
  ShieldIcon,
  SunIcon,
  UsersIcon,
} from "lucide-react"

import logo from "@/app/icon.svg"
import { ACCOUNTS, CONNECTED_APP, TEACHER_APP_DOWNLOAD, type Me, type Review } from "@/lib/api"
import { useTeacherApp } from "@/lib/teacher-app"
import { PersonAvatar } from "@/components/person-avatar"
import { ServerAlerts } from "@/components/server-alerts"
import { useMe, useSignOut } from "@/components/session"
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
const screens = (me: Me) => me.role !== null && me.screens
const screensAdmin = (me: Me) => me.role === "admin" && me.screens
const updates = (me: Me) => me.role === "admin" && me.updates
const files = (me: Me) => me.files
const accounts = (me: Me) => me.accounts.on
const accountAdmin = (me: Me) => me.accounts.on && me.accounts.admin

const master = (me: Me) => me.master

const NAV: { label: string; items: NavItem[] }[] = [
  {
    label: "Laboratuvar",
    items: [
      { href: "/", label: "Bilgisayarlar", icon: LaptopIcon, show: lab },
      { href: "/screens/", label: "Ekranlar", icon: MonitorPlayIcon, show: screens },
      { href: "/apps/", label: "Uygulamalar", icon: AppWindowIcon, show: lab },
      // What room actions may start (ADR 0016): only with screens, where they run.
      { href: "/programs/", label: "Programlar", icon: RocketIcon, show: screensAdmin },
      { href: "/wallpapers/", label: "Duvar kağıtları", icon: ImageIcon, show: labAdmin },
      { href: "/updates/", label: "Güncellemeler", icon: RefreshCwIcon, show: updates },
      { href: "/activity/", label: "Etkinlik", icon: ScrollTextIcon, show: lab },
      { href: "/flags/", label: "Takip", icon: FlagIcon, show: lab },
      { href: "/rooms/", label: "Derslikler", icon: DoorOpenIcon, show: lab },
      { href: "/files/", label: "Dosyalar", icon: FolderDownIcon, show: files },
      { href: "/changes/", label: "Değişiklikler", icon: HistoryIcon, show: labAdmin },
    ],
  },
  {
    label: "Hesaplar",
    items: [
      { href: "/accounts/", label: "Öğrenciler", icon: GraduationCapIcon, show: accounts },
      { href: "/accounts/import/", label: "İçe aktar", icon: FileUpIcon, show: accountAdmin },
      { href: "/accounts/term/", label: "Dönem sonu", icon: CalendarSyncIcon, show: accountAdmin },
      { href: "/accounts/staff/", label: "Personel", icon: UsersIcon, show: accountAdmin },
      { href: "/accounts/history/", label: "Geçmiş", icon: HistoryIcon, show: accountAdmin },
    ],
  },
  {
    label: "Yönetim",
    items: [{ href: "/master/", label: "Sunucu işlemleri", icon: ShieldIcon, show: master }],
  },
]

/** Everyone's, from the user menu (ADR 0026). */
const OWN_ACCOUNT = { href: "/account/", label: "Hesabım" }

export function AppShell({ children }: { children: ReactNode }) {
  const me = useMe()
  const raw = usePathname()
  const path = raw.endsWith("/") ? raw : `${raw}/`
  const router = useRouter()
  const groups = NAV.map((group) => ({ ...group, items: group.items.filter((item) => item.show(me)) })).filter(
    (group) => group.items.length > 0,
  )
  const items = groups.flatMap((group) => group.items)
  const current = path === OWN_ACCOUNT.href ? OWN_ACCOUNT : items.find((item) => item.href === path)
  const home = items[0]?.href ?? "/"
  // Open import decisions, for the badge on Import: account admins only.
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
                <Image src={logo} alt="" className="size-8 rounded-lg" />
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
                      {item.href === "/accounts/import/" && !!reviews?.reviews.length && (
                        <SidebarMenuBadge>{reviews.reviews.length}</SidebarMenuBadge>
                      )}
                    </SidebarMenuItem>
                  ))}
                </SidebarMenu>
              </SidebarGroupContent>
            </SidebarGroup>
          ))}
          {me.apps.length > 0 && (
            <SidebarGroup>
              <SidebarGroupLabel>Diğer</SidebarGroupLabel>
              <SidebarGroupContent>
                <SidebarMenu>
                  {me.apps.map((app) => (
                    <SidebarMenuItem key={app.id}>
                      {/* Another address: a full page load, not the dashboard's router. */}
                      <SidebarMenuButton render={<a href={`${CONNECTED_APP}/${app.id}`} />} tooltip={app.title}>
                        <ExternalLinkIcon />
                        <span>{app.title}</span>
                      </SidebarMenuButton>
                    </SidebarMenuItem>
                  ))}
                </SidebarMenu>
              </SidebarGroupContent>
            </SidebarGroup>
          )}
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
        <div className="flex min-w-0 flex-1 flex-col gap-4 p-4 md:p-6">
          <ServerAlerts />
          {current ? children : null}
        </div>
      </SidebarInset>
    </SidebarProvider>
  )
}

const noSubscription = () => () => {}

/** The teacher program runs on Windows only (ADR 0014). */
function useWindows() {
  return useSyncExternalStore(noSubscription, () => /Windows/.test(navigator.userAgent), () => false)
}

function UserMenu() {
  const me = useMe()
  const signOut = useSignOut()
  const windows = useWindows()
  const { inApp } = useTeacherApp()
  const { theme, setTheme } = useTheme()

  return (
    <SidebarMenu>
      <SidebarMenuItem>
        <DropdownMenu>
          <DropdownMenuTrigger render={<SidebarMenuButton size="lg" />}>
            <PersonAvatar account={me.account} name={me.name} photo={me.photo} />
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
              <DropdownMenuLabel>Tema</DropdownMenuLabel>
              <DropdownMenuRadioGroup value={theme ?? "system"} onValueChange={(value) => setTheme(String(value))}>
                <DropdownMenuRadioItem value="system">
                  <MonitorIcon /> Sistem
                </DropdownMenuRadioItem>
                <DropdownMenuRadioItem value="light">
                  <SunIcon /> Açık
                </DropdownMenuRadioItem>
                <DropdownMenuRadioItem value="dark">
                  <MoonIcon /> Koyu
                </DropdownMenuRadioItem>
              </DropdownMenuRadioGroup>
            </DropdownMenuGroup>
            <DropdownMenuSeparator />
            {me.teacherApp && windows && !inApp && (
              <DropdownMenuItem onClick={() => window.location.assign(TEACHER_APP_DOWNLOAD)}>
                <DownloadIcon /> Programı indir
              </DropdownMenuItem>
            )}
            <DropdownMenuItem render={<Link href={OWN_ACCOUNT.href} />}>
              <CircleUserRoundIcon /> {OWN_ACCOUNT.label}
            </DropdownMenuItem>
            <DropdownMenuItem onClick={() => void signOut()}>
              <LogOutIcon /> Çıkış yap
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </SidebarMenuItem>
    </SidebarMenu>
  )
}

export function roleLabel(me: Me): string {
  const lab = me.role === "admin" ? "Yönetici" : me.role === "teacher" ? "Öğretmen" : null
  const accounts = me.accounts.admin ? "Hesap yöneticisi" : null
  return [lab, accounts].filter(Boolean).join(", ")
}
