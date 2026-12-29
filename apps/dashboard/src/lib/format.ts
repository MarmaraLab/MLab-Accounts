// Times come from the server in UTC (ISO 8601) and are shown in the browser's time zone, in Turkish.

const dateTime = new Intl.DateTimeFormat("tr-TR", {
  day: "2-digit",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
})
const timeOnly = new Intl.DateTimeFormat("tr-TR", { hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" })
const relative = new Intl.RelativeTimeFormat("tr", { numeric: "auto" })

export function formatTime(iso: string | null | undefined): string {
  return iso ? dateTime.format(new Date(iso)) : "—"
}

const dateOnly = new Intl.DateTimeFormat("tr-TR", { day: "numeric", month: "long", year: "numeric" })

export function formatDate(iso: string): string {
  return dateOnly.format(new Date(iso))
}

export function formatClock(iso: string): string {
  return timeOnly.format(new Date(iso))
}

export function isToday(iso: string): boolean {
  return new Date(iso).toDateString() === new Date().toDateString()
}

export function ago(iso: string | null | undefined): string {
  if (!iso) return "hiç"
  const seconds = Math.round((new Date(iso).getTime() - Date.now()) / 1000)
  for (const [unit, size] of [["day", 86400], ["hour", 3600], ["minute", 60]] as const) {
    if (Math.abs(seconds) >= size) return relative.format(Math.round(seconds / size), unit)
  }
  return "az önce"
}

const decimal = new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 1 })

export function formatSize(bytes: number): string {
  for (const [unit, size] of [["GB", 1024 ** 3], ["MB", 1024 ** 2], ["KB", 1024]] as const) {
    if (bytes >= size) return `${decimal.format(bytes / size)} ${unit}`
  }
  return `${bytes} bayt`
}

/** "3 öğrenci": Turkish nouns stay singular after a number. */
export function plural(n: number, noun: string): string {
  return `${n} ${noun}`
}

/** For matching names as people type them: Turkish lower case, then ASCII (ç→c, ı→i, …). */
export function fold(text: string): string {
  return text
    .toLocaleLowerCase("tr")
    .normalize("NFKD")
    .replace(/ı/g, "i")
    .replace(/[\u0300-\u036f]/g, "")
}
