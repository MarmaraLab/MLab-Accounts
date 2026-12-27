# MLab Accounts

[English](README.md) | Türkçe

Okulun kendi sunucusunda çalışan öğrenci hesapları ve bilgisayar laboratuvarı yönetimi. Her
öğrencinin, okulun öğrenci listesinden açılan tek bir hesabı olur. Öğrenci bu hesapla laboratuvar
bilgisayarlarında oturum açar, dosyalarına ulaşır ve okulun web uygulamalarına girer. Öğretmenler ve
yöneticiler laboratuvarı tek bir panelden yönetir.

Resimlerdeki bütün adlar ve hesaplar uydurmadır.

![Bir dersliğin ekranları](docs/images/screens.png)

> **Durum:** geliştirildi, bir Windows 11 dizüstü bilgisayarda ve sanal makinelerde denendi. Henüz bir
> okulda kullanılmıyor.

## Neler yapar

### Hesaplar

- **Okulun listesinden açılır.** `.xlsx`, `.xls` ya da `.csv` dosyasını yükleyin, nelerin değişeceğini
  görün, sonra uygulayın. Yeni gelen, sınıfı değişen, ayrılan ve geri dönen öğrencilerin hepsi işlenir.
- **Kullanıcı adı okul numarasıdır** (`611`). Okul bir numarayı başka bir öğrenciye verirse önce eski hesap
  ve dosyaları silinir; bir öğrenciden diğerine hiçbir şey geçmez.
- **Her yıla temiz başlangıç.** Seçtikleriniz dışındaki öğrencilerin klasörleri boşaltılır; seçim elle ya da Excel
  dosyasıyla yapılır. Ayrılanların hesabı belirlediğiniz süre sonunda ya da hemen silinir.
- **Şifre fişleri** yazdırılıp dağıtılır. Öğrenci ilk oturumda kendi şifresini belirler.
- **Kişisel dosyalar** her laboratuvar bilgisayarında `H:` sürücüsü olarak açılır. Her öğrencinin bir
  alan sınırı vardır.
- **Öğretmenler şifre sıfırlayabilir.** Hesap yöneticileri ayrıca birçok öğrencinin şifresini birden
  sıfırlayabilir, sınıfını değiştirebilir ya da hesabını devre dışı bırakabilir.

![Uygulanmadan önce bir öğrenci listesi](docs/images/import.png)

![Üçü seçili öğrenciler](docs/images/students.png)

### Laboratuvar bilgisayarları

- **Canlı ekranlar:** bir dersliğin bütün ekranları ya da tek bir bilgisayarın yakından görünümü.
- **İşlemler,** bütün derslik ya da seçtiğiniz bilgisayarlar için: kilitleme, mesaj gönderme, web sitesi
  ya da program açma, oturum kapatma, yeniden başlatma, kapatma.
- **Her öğrenciden sonra temizlik.** Oturum kapanınca öğrencinin profili bilgisayardan silinir, `H:`
  sürücüsündeki dosyaları kalır.
- **Uygulamalar** winget kataloğundan seçilir ve bütün bilgisayarlara, başında kimse olmadan kurulur.
- **Windows güncellemeleri** önce deneme bilgisayarlarına, üç hafta sonra ya da bir yönetici
  onaylayınca ötekilere gider.
- **Ağ yokken de çalışır.** Öğretmen, bilgisayarları 10 dakikada bir değişen bir kodla açabilir.
- **Etkinlik kaydı** oturumları, açılan programları ve girilen siteleri tutar. Bir yönetici açana kadar
  kapalıdır. Okul onaylamadan açılmamalıdır.
- **USB bellekten Windows kurulumu.** Bellek, kurulumun sorularını kendisi yanıtlar ve bilgisayarlara
  bir listeden ad verebilir.

![Bir bilgisayarın canlı ekranı](docs/images/live-view.png)

![Laboratuvarın bilgisayarları](docs/images/pcs.png)

## Parçalar nasıl bağlanıyor

```mermaid
flowchart LR
  subgraph server["Okulun sunucusu (Docker)"]
    dc["Samba AD<br>hesaplar, oturum açma, H: sürücüleri"]
    registry["Kayıt sistemi<br>öğrenci listeleri"]
    pcs["PC sunucusu<br>ve panel"]
    authelia["Authelia<br>web girişi"]
    webapi["Veyon WebAPI<br>ekranlar"]
  end
  lab["Laboratuvar bilgisayarları<br>Windows, mlab-agent, Veyon"]
  staff["Öğretmenler ve yöneticiler"]
  staff --> pcs
  staff -. şifre .-> authelia
  pcs --> registry --> dc
  authelia --> dc
  pcs --> webapi --> lab
  lab -->|oturum, dosyalar| dc
  lab -->|durum, ayarlar| pcs
```

Aşağıdaki belgeler İngilizcedir.

| Klasör | İçinde ne var |
| --- | --- |
| [`deploy/`](deploy/README.md) | Sunucunun kurulumu, Windows kurulumu ve bilgisayarların etki alanına alınması |
| [`registry/`](registry/README.md) | Öğrenci listeleri, hesaplar, kişisel klasörler ve şifre fişleri |
| [`apps/lab-pcs/`](apps/lab-pcs/README.md) | Windows ajanı, PC sunucusu ve [öğretmen programı](apps/lab-pcs/teacher-app/README.md) |
| [`apps/dashboard/`](apps/dashboard/README.md) | Web paneli |
| [`docs/decisions/`](docs/decisions/README.md) | Kararlar ve gerekçeleri, her dosyada bir karar |
| `spikes/` | İlk denemeler, bulguları için saklanıyor |

## Kurulum

Ubuntu LTS ya da Debian kurulu, en az 2 GB bellekli (6 GB rahat eder), okul ağında sabit adresi olan bir
makine ve öğrenci dosyaları için ikinci bir disk gerekir.

```sh
git clone <bu depo> /opt/mlab && cd /opt/mlab
cp deploy/.env.example deploy/.env && chmod 600 deploy/.env
$EDITOR deploy/.env                      # her ayar dosyada açıklanıyor
sudo deploy/bootstrap.sh --format-homes /dev/disk/by-id/<öğrenci dosyalarının diski>
```

**`--format-homes` o diski siler.** Gerisi [`deploy/README.md`](deploy/README.md) dosyasında: ilk
yönetici, bilgisayarlar, yedekler ve başka bir makineye taşıma.

## Gizlilik

- Öğrenci verileri okulun sunucusunda kalır. Arkasında bir bulut hizmeti yoktur.
- Her öğrenci için okul numarası, ad soyad, sınıf ve hesap tutulur. TC kimlik numarası, doğum tarihi ya
  da e-posta adresi tutulmaz.
- Şifreler yalnızca Samba AD'de saklanır. İlk şifre fişte yazar, bu yüzden fiş dosyasını yazdırdıktan
  sonra silin.

## Henüz olmayanlar

- Okul dışından web uygulamalarına giriş.
- Aynı hesapla okulun Wi-Fi ağına giriş (802.1X).

## Lisans

[GNU Affero Genel Kamu Lisansı v3.0](LICENSE). Değiştirilmiş bir sürümü hizmet olarak sunarsanız,
kaynak kodunu hizmetin kullanıcılarına da sunmanız gerekir.
