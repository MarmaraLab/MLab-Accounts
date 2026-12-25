// Turkish names for what the servers record in English: change-log actions and job states.
// Anything not listed shows as the server sent it.

const ACTIONS: Record<string, string> = {
  // PC server (ADR 0009)
  "PC changed": "Bilgisayar değişti",
  "own password changed": "Kendi şifresini değiştirdi",
  "second factor on": "Doğrulama kodu açıldı",
  "second factor off": "Doğrulama kodu kapatıldı",
  "second factor taken off": "Başkasının doğrulama kodu kapatıldı",
  "sessions ended": "Oturumları kapatıldı",
  "PCs moved": "Bilgisayarlar taşındı",
  "PC role set": "Bilgisayar görevi",
  "PCs forgotten": "Bilgisayarlar silindi",
  "room added": "Derslik eklendi",
  "room removed": "Derslik silindi",
  "room's offline secret replaced": "Derslik kodu yenilendi",
  "room's teachers set": "Derslik öğretmenleri",
  "offline code shown": "Derslik kodu gösterildi",
  "offline QR shown": "Derslik karekodu gösterildi",
  "app added": "Uygulama eklendi",
  "app removed": "Uygulama çıkarıldı",
  "file added": "Dosya eklendi",
  "file changed": "Dosya ayarı değişti",
  "file removed": "Dosya silindi",
  // Screens and room actions (ADRs 0013, 0016)
  "Screen locked": "Ekran kilitlendi",
  "Screen unlocked": "Ekran kilidi açıldı",
  "screens locked": "Ekranlar kilitlendi",
  "keyboards and mice locked": "Klavye ve fare kilitlendi",
  "screens unlocked": "Kilitler açıldı",
  "message sent": "Mesaj gönderildi",
  "website opened": "Web sitesi açıldı",
  "program started": "Program başlatıldı",
  "signed out": "Oturum kapatıldı",
  restarted: "Yeniden başlatıldı",
  "shut down": "Kapatıldı",
  "program added": "Program eklendi",
  "program removed": "Program çıkarıldı",
  "activity log switched": "Etkinlik kaydı",
  "agent test PCs": "Deneme bilgisayarları",
  "agent released": "Ajan sürümü dağıtıldı",
  "agent held back": "Ajan dağıtımı durduruldu",
  "update mode": "Windows güncelleme ayarı",
  "update released": "Güncelleme dağıtıldı",
  "update held": "Güncelleme durduruldu",
  "update undecided": "Güncelleme kararı kaldırıldı",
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
  homes: "Ev klasörleri onarıldı",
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

// What lab PC agents report (the PC panel's events). Their details stay as sent.
const EVENTS: Record<string, string> = {
  "agent-stopped": "Ajan durdu",
  "agent-updating": "Ajan güncelleniyor",
  "agent-updated": "Ajan güncellendi",
  "agent-update-failed": "Ajan güncellenemedi",
  "app-installing": "Uygulama kuruluyor",
  "app-installed": "Uygulama kuruldu",
  "app-failed": "Uygulama kurulamadı",
  command: "Komut",
  "unknown-command": "Bilinmeyen komut",
  "config-rejected": "Ayarlar reddedildi",
  error: "Hata",
  language: "Dil ayarlandı",
  "offline-mode-on": "Çevrimdışı mod açıldı",
  "offline-mode-off": "Çevrimdışı mod kapandı",
  "offline-session-start": "Çevrimdışı oturum açıldı",
  "offline-session-end": "Çevrimdışı oturum kapandı",
  "shared-closed": "Ortak klasörler kapatıldı",
  "shared-reopened": "Ortak klasörler açıldı",
  "shared-sweep": "Ortak klasör temizliği",
  "recovery-off": "Windows sıfırlama seçeneği kapatıldı",
  "recovery-on": "Windows sıfırlama seçeneği açıldı",
  "update-installed": "Windows güncellemesi kuruldu",
  "update-failed": "Windows güncellemesi kurulamadı",
  "update-restart": "Güncelleme için yeniden başlatma",
  "veyon-config": "Veyon ayarları",
  "veyon-rooms": "Veyon derslik listesi",
  wallpaper: "Duvar kağıdı",
  wifi: "Wi-Fi",
  "wifi-profile": "Wi-Fi profili",
  "wifi-locked": "Wi-Fi kilitlendi",
  "wifi-unlocked": "Wi-Fi kilidi açıldı",
  wipe: "Profil silme",
  "wipe-skipped": "Profil silme atlandı",
  "wipe-gave-up": "Profil silinemedi",
}

export function eventLabel(kind: string): string {
  return EVENTS[kind] ?? kind
}

export const JOB_STATES: Record<string, string> = {
  queued: "sırada",
  running: "sürüyor",
  done: "bitti",
  failed: "başarısız",
}
