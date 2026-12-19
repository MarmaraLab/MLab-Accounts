// Turkish names for what the servers record in English: change-log actions and job states.
// Anything not listed shows as the server sent it.

const ACTIONS: Record<string, string> = {
  // PC server (ADR 0009)
  "PC changed": "Bilgisayar değişti",
  "PCs moved": "Bilgisayarlar taşındı",
  "PC role set": "Bilgisayar görevi",
  "PCs forgotten": "Bilgisayarlar silindi",
  "room added": "Derslik eklendi",
  "room removed": "Derslik silindi",
  "room's offline secret replaced": "Derslik kodu yenilendi",
  "room's teachers set": "Derslik öğretmenleri",
  "app added": "Uygulama eklendi",
  "app removed": "Uygulama çıkarıldı",
  "activity log switched": "Etkinlik kaydı",
  maintenance: "Bakım",
  "maintenance ended": "Bakım bitti",
  "profile wipe": "Profil silme",
  // Registry (ADR 0010)
  create: "Hesap açıldı",
  disable: "Devre dışı",
  reactivate: "Yeniden etkin",
  rename: "Ad değişti",
  class: "Sınıf değişti",
  reset: "Şifre sıfırlandı",
  "staff create": "Personel eklendi",
  "staff role": "Görev değişti",
  "staff disable": "Personel devre dışı",
  "staff reactivate": "Personel yeniden etkin",
  "staff rename": "Ad değişti",
  "staff reset": "Şifre sıfırlandı",
}

export function actionLabel(action: string): string {
  return ACTIONS[action] ?? action
}

export const JOB_STATES: Record<string, string> = {
  queued: "sırada",
  running: "sürüyor",
  done: "bitti",
  failed: "başarısız",
}
