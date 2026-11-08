# Ders Defteri

**Özel ders velilerinin ödemelerini, asistan komisyonunu ve haftalık ders programını tek yerden takip eden, kendi sunucunuzda çalışan küçük bir web uygulaması.**

Veliyi ve çocuğunu ekleyin, verilen ders saatlerini girin, tek tıkla hazır ödeme mesajını gönderin, dekontu yükleyip ödemeyi kapatın. Asistan payı otomatik hesaplanır; haftalık program sürükle-bırak ile hazırlanır ve PNG olarak paylaşılır.

![Özet sayfası](docs/screenshots/ozet.jpg)

> Görsellerdeki tüm isimler ve tutarlar uydurma demo verisidir.

---

## İçindekiler

- [Özellikler](#özellikler)
- [Ekran görüntüleri](#ekran-görüntüleri)
- [Örnek iş akışı](#örnek-iş-akışı)
- [Teknoloji](#teknoloji)
- [Yerelde çalıştırma](#yerelde-çalıştırma)
- [Sunucuya kurulum (Ubuntu, Docker'sız)](#sunucuya-kurulum-ubuntu-dockersız)
- [Güncelleme](#güncelleme)
- [Yedekleme ve geri yükleme](#yedekleme-ve-geri-yükleme)
- [Mesaj taslakları](#mesaj-taslakları)
- [Komisyon hesabı](#komisyon-hesabı)
- [Veli / öğrenci portalı](#veli--öğrenci-portalı)
- [Takvim aboneliği (Google Takvim / iPhone)](#takvim-aboneliği-google-takvim--iphone)
- [Google Takvim (taslak)](#google-takvim-taslak)
- [Telegram botu](#telegram-botu)
- [Güvenlik](#güvenlik)
- [Proje yapısı](#proje-yapısı)
- [Yönetim komutları](#yönetim-komutları)
- [Testler](#testler)

---

## Özellikler

| | |
|---|---|
| 🔐 **Giriş zorunlu** | Oturum açmadan hiçbir sayfa görünmez. IP ve kullanıcı adı bazında hatalı şifre kilidi, CSRF koruması, güvenli çerezler, HSTS/CSP; şifre değişince diğer cihazlardaki oturumlar kapanır. Birden fazla tam yetkili kullanıcı. |
| 👨‍👩‍👧 **Veliler ve öğrenciler** | Bir veliye birden fazla çocuk. Her çocuğa bir renk ve kendi tarifesi (online / yüz yüze saatlik ücret). |
| 💳 **Ödemeler** | Ders saati girilince tutar tarifeden otomatik hesaplanır; **küsuratlı saat** desteklenir (ör. 1,5 saat). Son ödeme tarihi, gecikme takibi, iptal / geri alma. |
| ➗ **Kısmi ödeme ve veli bakiyesi** | Veli eksik öderse kalan tutar velinin bakiyesine borç yazılır (veya hemen yeni ödeme açılır); fazla öderse alacak yazılır. Sonraki ödemede tek tıkla eklenir/düşülür ve mesajda ayrı satır olarak görünür. |
| 💬 **Hazır mesaj** | Velinin adı, ders satırları ve toplam tutarla dolu mesaj; tek tıkla kopyala, telefonun SMS uygulamasında veya WhatsApp'ta aç. |
| 🧾 **Dekont** | Ödeme kapatılırken resim veya PDF dekont eklenir; dosyalar yalnızca giriş yapmış kullanıcılara gösterilir. |
| 💰 **Asistan komisyonu** | Varsayılan olarak yüzde veya saat başı sabit tutar; öğrenciye özel oran tanımlanabilir. Kazanılan, ödenen ve kalan bakiye ayrı sayfada. |
| 📅 **Haftalık program** | Tarihli, hafta hafta gezilebilen program; her haftanın programı ayrıdır, "Geçen haftayı kopyala" ile tek tıkla doldurulur. Öğrenciyi sürükleyip saate bırakın; **art arda saatler tek blok olur**, bloğun **alt kenarını çekerek** süreyi uzatıp kısaltın, bloğu bütün olarak taşıyın. Yüz yüze / online seçimi, günlük doluluk oranı, müsait günler. **PNG olarak indir.** |
| 🎉 **Resmi tatiller ve özel günler** | Ulusal ve dini bayramlar (arifeler yarım gün) programda kırmızı görünür; yarıyıl tatili, sınav haftası gibi günleri tarih aralığıyla kendiniz ekleyin. |
| 📚 **Ders kayıtları** | Programdaki derse tıklayıp “derste işlenen konu” yazın; ödev, PDF ve görsel ekleyin. Programda olmayan dersler elle girilir. “Sadece bize not” veli/öğrenciye görünmez. |
| 👪 **Veli ve öğrenci portalı** | Tek giriş sayfası: hoca/asistan yönetim paneline, veli ve öğrenci kendi portalına gider. Veli: çocuklarının programı, işlenen konular, PDF'ler, ödemeler ve bakiye; öğrenci: sadece programı ve işlenen konular. Hesaplar veli sayfasından tek tıkla, hazır giriş mesajıyla. |
| 🗓️ **Takvim aboneliği** | Dersler gizli bir takvim linkiyle Google Takvim / iPhone takvimine eklenir (Google Cloud kurulumu gerekmez); Google Takvim'in gizli iCal adresi yapıştırılırsa oradaki etkinlikler programda “Dolu” görünür. |
| 🔄 **Google Takvim API (taslak, ertelendi)** | Anlık, çift yönlü senkron. Kod hazır; Google Cloud kimlik bilgileri girilene kadar kapalıdır. |
| ⛔ **Dolu saatler** | Ders dışında meşgul olduğunuz saatleri (okul, iş…) açıklamayla işaretleyin; dolu saate ders eklenemez. |
| 🖱️ **Hızlı düzenleme** | Programda sağ tıkla (telefonda uzun basarak) sil, 5 saniye içinde "Geri al". |
| 📝 **Ortak notlar** | Not bir öğrenciye bağlanabilir, birine atanabilir, hatırlatma tarihi alabilir; arama ve filtreler, veli sayfasında ilgili notlar. Atanan kişiye Telegram'dan haber gider, günü gelen notlar sabah özetinde. |
| 🤖 **Telegram botu** | Butonlu menü: özet, günün dersleri, haftalık program, bekleyen/geciken ödemeler (tek tuşla “Ödendi”), hatırlatma metni, notlar, veli arama, aylık özet. Birden fazla kişi kendi koduyla bağlanır; butonlar Ayarlar'dan seçilip sıralanır. Her sabah 09:00 özeti. |
| 📊 **Raporlar** | Ay, yıl veya tarih aralığı: tahsilat, komisyon, oluşturulan ödemeler ve tahsil oranı, programdaki / ödemeye yazılan ders saati (fark), saat başı ortalama, ortalama ödeme süresi, son 12 ay grafiği, öğrenci ve veli dökümü, gün bazında ders saati. Yazdır / PDF ve 5 çeşit CSV. Veli için yazdırılabilir **hesap dökümü**. |
| 🕓 **İşlem geçmişi** | Kim, ne zaman, ne yaptı: ödeme, veli, program, ayar ve giriş kayıtları; her ödemenin kendi geçmişi. |
| 💾 **Haftalık yedek** | Her pazar otomatik yedek: **veritabanı + tüm dekontlar** tek dosyada; toplam 100 MB'ı aşınca en eski yedekler silinir. Ayarlar'dan elle yedek alıp indirin. |
| 📱 **Telefona kurulabilir (PWA)** | "Ana ekrana ekle" ile uygulama gibi açılır; telefonda alt menü, dokun-dokun ile program düzenleme. Açık / koyu tema otomatik. |
| 🙈 **Arama motorlarına kapalı** | `robots.txt` tüm botları ve bilinen yapay zekâ tarayıcılarını engeller; tüm sayfalarda `noindex` başlığı. |

---

## Ekran görüntüleri

### Ödemeler
Tüm ödemeler, özet kartları ve durum filtreleri (Tümü / Bekleyen / Geciken / Ödenen / İptal).

![Ödemeler](docs/screenshots/odemeler.jpg)

### Ödeme detayı: hazır mesaj ve tahsilat
Mesaj, ödemedeki ders saatlerinden otomatik oluşur. "Ödeme alındı" formunda komisyon canlı hesaplanır, dekont eklenebilir.

![Ödeme detayı](docs/screenshots/odeme-detay.jpg)

### Haftalık program
Hafta hafta gezilir; gün başlıklarında tarih, doluluk oranı ve varsa resmi tatil / özel gün yazar. Öğrenciler ve "Dolu" kutusu soldan sürüklenir. Art arda saatler tek blok olur; bloğun alt kenarı çekilerek süre uzatılır / kısaltılır, aynı saatteki dersler yan yana görünür.

![Haftalık program](docs/screenshots/haftalik-program.jpg)

"PNG indir" butonunun ürettiği paylaşılabilir görsel:

![Program PNG çıktısı](docs/screenshots/program-png-ciktisi.png)

### Komisyon
Tamamlanan her ödemede asistan payı eklenir; asistana yapılan ödemeler bakiyeden düşülür.

![Komisyon](docs/screenshots/komisyon.jpg)

### Raporlar
Ay, yıl veya tarih aralığı: tahsilat, komisyon, tahsil oranı, programdaki / ödemeye yazılan ders saati, son 12 ay grafiği, öğrenci ve veli dökümü. Yazdır / PDF ve CSV.

![Raporlar](docs/screenshots/raporlar.jpg)

### Notlar
Not bir öğrenciye bağlanır, birine atanır, hatırlatma tarihi alır; günü gelen ve geciken notlar öne çıkar.

![Notlar](docs/screenshots/notlar.jpg)

### Veli detayı
Çocuklar, tarifeleri, öğrenciye özel komisyon, ilgili açık notlar ve tüm ödeme geçmişi.

![Veli detayı](docs/screenshots/veli-detay.jpg)

### Derste işlenen konu
Programda derse tıklayınca konu yazılır; konusu ve dosyası olan dersler programda 📄 işaretiyle görünür.

![Programda ders penceresi](docs/screenshots/program-konu.jpg)

Ders kaydı: konu, ödev, PDF/görsel dosyalar ve sadece hoca/asistanın gördüğü not.

![Ders kaydı](docs/screenshots/ders-kaydi.jpg)

### Portal erişimi
Veli sayfasından veli ve öğrenci hesabı açılır; şifre bir kez, gönderilmeye hazır mesajla gösterilir.

![Portal erişimi](docs/screenshots/portal-erisimi.jpg)

### Tek giriş sayfası
Hoca ve asistan da veliler ve öğrenciler de buradan girer; herkes kendi ekranına yönlenir.

![Giriş](docs/screenshots/giris.jpg)

### Veli portalı
Bu haftanın ve gelecek haftanın dersleri, son işlenen konular, ödevler ve indirilebilir dosyalar, bekleyen ödeme.

![Veli portalı](docs/screenshots/portal-veli.jpg)

İşlenen konular (çocuğa göre filtrelenebilir):

![İşlenen konular](docs/screenshots/portal-konular.jpg)

Ödemeler ve bakiye (komisyon ve iç notlar görünmez):

![Portal ödemeler](docs/screenshots/portal-odemeler.jpg)

### Öğrenci portalı
Öğrenci yalnızca kendi programını ve işlenen konuları görür; ödeme menüsü yoktur.

![Öğrenci portalı](docs/screenshots/portal-ogrenci.jpg)

---

## Örnek iş akışı

1. **Veliler → Yeni veli:** "Nurgül Yılmaz" ve telefonu eklenir.
2. **Öğrenci ekle:** Çocuğu "Ali", renk seçilir; tarife online 1000 ₺, yüz yüze 1250 ₺.
3. **Ödeme ekle:** 2 saat online + 1 saat yüz yüze girilir → tutar otomatik **3.250 ₺**.
4. **Hatırlatma:** Ödeme sayfasında hazır mesaj "Kopyala" veya "SMS'te aç" ile gönderilir; ödeme "hatırlatıldı" olarak işaretlenir.
5. **Ödeme alındı:** Dekont yüklenir, "Ödemeyi tamamla" denir. Varsayılan %20 ile **650 ₺** komisyon bakiyeye eklenir.
6. **Komisyon:** Asistana ödeme yapıldığında "Bakiyeden düş" ile kaydedilir.

---

## Teknoloji

- **Python 3.10+**, **Flask**, **SQLite** (WAL modu)
- Sunucu tarafında Jinja şablonları; istemcide saf JavaScript ve CSS (derleme adımı yok)
- [html2canvas](https://html2canvas.hertzen.com/) (PNG dışa aktarma, depoya dahil)
- Üretimde **gunicorn** + **systemd**; dışarıya Cloudflare Tunnel veya nginx ile açılır
- Docker gerekmez; uygulama ~30 MB RAM kullanır

---

## Yerelde çalıştırma

```bash
git clone https://github.com/Asimmimx/ders-defteri.git
cd ders-defteri

python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

python manage.py create-user asistan --name "Asistan"   # şifre sorar
python manage.py run                                     # http://127.0.0.1:5000
```

Veriler varsayılan olarak proje içindeki `data/` klasöründe tutulur (git'e girmez).

---

## Sunucuya kurulum (Ubuntu, Docker'sız)

```bash
sudo git clone https://github.com/Asimmimx/ders-defteri.git /opt/odemetakip
sudo bash /opt/odemetakip/deploy/install.sh
cd /opt/odemetakip && sudo -u odemetakip .venv/bin/python manage.py create-user asistan --name "Asistan"
```

`deploy/install.sh` şunları yapar:

- `python3-venv` paketini kurar, `odemetakip` adlı sistem kullanıcısını oluşturur
- Verileri `/var/lib/odemetakip` altında tutar (veritabanı, dekontlar, yedekler)
- Rastgele `SECRET_KEY` içeren `.env` dosyası oluşturur (yalnızca ilk kurulumda)
- Sanal ortamı kurar, `odemetakip.service` (gunicorn, `127.0.0.1:8098`), `odemetakip-backup.timer` (pazar 03:00),
  `odemetakip-notify.timer` (her gün 09:00 Telegram özeti), `odemetakip-bot.service` (butonlu Telegram botu, uzun sorgu)
  ve `odemetakip-ics.timer` (15 dakikada bir dış takvimden dolu saat aktarımı) servislerini etkinleştirir

Uygulama yalnızca `127.0.0.1:8098` adresini dinler. Dışarıya açmak için:

**Cloudflare Tunnel**

```yaml
ingress:
  - hostname: odeme.ornek.com
    service: http://127.0.0.1:8098
  - service: http_status:404
```

```bash
cloudflared tunnel route dns <tünel-adı> odeme.ornek.com
```

**nginx**

```nginx
server {
    server_name odeme.ornek.com;
    client_max_body_size 15m;
    location / {
        proxy_pass http://127.0.0.1:8098;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

### Ortam değişkenleri (`.env`)

| Değişken | Açıklama |
|---|---|
| `SECRET_KEY` | Oturum imzalama anahtarı (uzun ve rastgele olmalı) |
| `COOKIE_SECURE` | HTTPS arkasında `1` |
| `DATA_DIR` | Veritabanı, dekont ve yedek klasörü |

---

## Güncelleme

```bash
cd /opt/odemetakip && sudo git pull && sudo bash deploy/install.sh
```

Veritabanı şeması uygulama açılırken otomatik güncellenir; mevcut veriler korunur.

---

## Yedekleme ve geri yükleme

- `odemetakip-backup.timer` her **pazar 03:00**'te `manage.py backup` çalıştırır.
- Yedekler `DATA_DIR/backups/odeme-YYYYMMDD-HHMMSS-*.tar.gz` dosyasıdır; içinde `odeme.db` ve `uploads/` (dekontlar) bulunur.
- Toplam boyut **100 MB**'ı aşınca en eski yedekler silinir (en yeni yedek her zaman korunur).
- Ayarlar → Veritabanı yedekleri bölümünden elle yedek alınabilir ve indirilebilir.

Geri yükleme:

```bash
sudo systemctl stop odemetakip
cd /var/lib/odemetakip
sudo -u odemetakip sh -c 'rm -f odeme.db-wal odeme.db-shm && tar -xzf backups/odeme-20261108-030000-haftalik.tar.gz'
sudo systemctl start odemetakip
```

> `tar -xzf` hem `odeme.db` dosyasını hem `uploads/` klasörünü yerine koyar. Eski sürümden kalan `.db.gz` yedekler için:
> `gunzip -c backups/<dosya>.db.gz > odeme.db`

---

## Mesaj taslakları

Ayarlar → SMS / mesaj taslakları bölümünden düzenlenir. Kullanılabilen alanlar:

| Alan | Örnek çıktı |
|---|---|
| `{veli}` | Nurgül Yılmaz |
| `{ogrenci}` | Ali |
| `{ders_listesi}` | `2 saat online(2x1000)` ve alt satırda `1 saat yüz yüze(1x1250)` |
| `{tutar}` | 3.250 TL |
| `{onceki_bakiye}` | Önceki dönemden kalan: 250 TL (yoksa boş; `{ders_listesi}` içinde de otomatik yer alır) |
| `{ders_sayisi}` | 3 |
| `{ders_detay}` | 2 saat online + 1 saat yüz yüze |
| `{son_odeme}` | 5 Kasım 2026 |
| `{aciklama}` | Kasım 1. hafta |

Varsayılan taslak:

```text
Merhaba {veli}
Ödeme bilgisi için sizlere ulaşıyorum

{ders_listesi}
Toplam {tutar} ödeme göndermeniz uygundur
Ödemeyi gönderdikten sonra dekont gönderirseniz sevinirim

Teşekkür ederim🙏
```

---

## Komisyon hesabı

- **Yüzde:** `komisyon = ödenen tutar × oran / 100`
- **Saat başı sabit:** `komisyon = toplam ders saati × sabit tutar`
- Öğrenciye özel komisyon tanımlıysa o, değilse Ayarlar'daki varsayılan kullanılır.
- Komisyon ödeme **tamamlandığında** hesaplanır ve kayda yazılır; ayar sonradan değişse de eski kayıtlar değişmez. Tamamlarken tutar elle de düzeltilebilir.
- Ödeme oluşturulurken o anki saat ücretleri de kaydedilir; tarife değişse de eski ödemelerin tutarı ve mesajı bozulmaz.
- Kısmi ödemede komisyon **ödenen tutar** üzerinden hesaplanır; kalan tutar sonradan ödendiğinde onun komisyonu da eklenir.

---

## Veli / öğrenci portalı

Hoca, asistan, veliler ve öğrenciler **aynı adresten ve aynı giriş sayfasından** girer. Kullanıcı adı önce yönetici hesaplarında, sonra veli/öğrenci hesaplarında aranır:

| Kim giriyor | Nereye gider | Ne görür |
|---|---|---|
| Hoca / asistan | Yönetim paneli (`/`) | Her şey |
| Veli | Portal (`/portal/`) | Çocuklarının programı, işlenen konular, ödevler, PDF'ler, ödemeler ve bakiye |
| Öğrenci | Portal (`/portal/`) | Sadece kendi programı, işlenen konular, ödevler ve PDF'ler (ödeme yok) |

- **Hesap açma:** Veliler → veli → **Portal erişimi** → “Veli hesabı oluştur” / “Öğrenci hesabı oluştur”. Kullanıcı adı addan üretilir (ör. `nurgul.yilmaz`), şifre rastgeledir ve **sadece bir kez** hazır mesajla gösterilir (kopyala / WhatsApp). Şifre sıfırlama, erişimi kapatma ve silme aynı yerden.
- **Ayrı hesap tablosu:** Veli/öğrenci hesapları yönetici hesaplarından ayrı tutulur (`portal_users`) ve ayrı oturum kullanır; portal oturumu yönetim sayfalarını ve API'yi açamaz. Kullanıcı adları iki hesap türünde de benzersizdir.
- **Gizli kalanlar:** Komisyon, ödeme notları ve ders kaydındaki “Sadece bize not” portalda hiçbir zaman gösterilmez. Her sorgu giriş yapan kişinin kendi çocuklarıyla sınırlıdır; başka ailenin dosyası açılmaz.
- **Ders kaydı girme:** Programda derse tıklayıp “Derste işlenen konu” yazın; ödev ve PDF/görsel için “PDF ekle / ödev yaz →”. Programda olmayan dersler **Dersler** sayfasından elle eklenir; bu sayfa son 3 haftada konusu girilmemiş dersleri de listeler.
- Giriş mesajında yazan adres: Ayarlar → Veli / öğrenci portalı.

## Google Takvim (taslak)

Bu özellik **ertelendi**. Kod hazırdır ama Google Cloud'da OAuth istemcisi oluşturulup **Ayarlar → Google Takvim**'e girilene ve “Google ile bağlan” yapılana kadar hiçbir şey göndermez.

- Buradan Google'a: eklenen / taşınan / silinen dersler Google Takvim etkinliği olarak yazılır, güncellenir, silinir.
- Google'dan buraya: Google Takvimdeki (bizim yazmadığımız, tüm gün olmayan) etkinlikler programda “Dolu · Google: …” olarak görünür.
- Senkron `python manage.py gcal-sync` ile çalışır; 5 dakikada bir için sunucuda `systemctl enable --now odemetakip-gcal.timer`.
- Kurulum adımları Ayarlar sayfasında yazılıdır.

## Takvim aboneliği (Google Takvim / iPhone)

Google Cloud / OAuth kurulumu gerektirmeyen kolay yol (**Ayarlar → Takvim aboneliği**):

1. **Dersleri takvime gönder:** “Takvim linki oluştur” → çıkan gizli linki “Google Takvim'e ekle” ile (veya Google Takvim → Diğer takvimler → **URL ile**) ekleyin. iPhone/Mac için “iPhone / Mac'e ekle”. Art arda saatler tek etkinlik olur.
2. **Google'daki etkinlikleri “Dolu” göster:** Google Takvim → takvim → *Ayarlar ve paylaşım* → **iCal biçimindeki gizli adres**'i yapıştırın. Sunucu 15 dakikada bir okur (`manage.py ics-sync`, `odemetakip-ics.timer`); tekrarlayan etkinlikler, istisnalar ve değiştirilmiş tekrarlar desteklenir. Tüm gün ve “müsait” etkinlikler alınmaz.

- Takvim linki girişsiz çalışan tek veri adresidir; 32 karakterlik rastgele anahtar içerir, “Linki yenile” ile eskisi hemen geçersiz olur. Arama motorlarına kapalıdır (`noindex`).
- Google abone olunan takvimleri kendi aralığıyla (genelde birkaç saatte bir) yeniler; değişiklikler anlık yansımaz. Anlık senkron için aşağıdaki Google Takvim API taslağı gerekir.

## Telegram botu

1. Telegram'da **@BotFather** → `/newbot` ile bir bot oluşturun, verilen anahtarı (token) **Ayarlar → Telegram botu**'na kaydedin.
2. Sunucuda bot servisi çalışır: `odemetakip-bot.service` (`manage.py telegram-bot`). Telegram'a **uzun sorgu** ile bağlanır; dışarı açık yeni bir adres gerekmez.
3. **Her kişi kendi hesabıyla** “Telegram hesabımı bağla”ya basar, çıkan tek kullanımlık bağlantıyı (15 dk geçerli) telefonda açıp **Başlat**'a dokunur. Ortak grup için “Gruba ekle” bağlantısı.
4. Butonlar: Özet · Bugün · Bu hafta · Bekleyenler · Gecikenler · Tahsilatlar · Notlar · Not ekle · Veli ara · Bu ay · Komisyon · Paneli aç. Hangilerinin görüneceği ve sırası Ayarlar'dan seçilir.

Birden fazla kişi için gerekenler:

- Telegram kuralı gereği bot, kendisine önce yazmamış birine mesaj atamaz; herkesin bir kez **Başlat** demesi şarttır.
- Bağlı olmayan sohbetler botu kullanamaz. Bot üzerinden yapılan her değişiklik (ödendi, not, hatırlatma) **o kişinin adıyla** işlem geçmişine yazılır; grupta basan kişi kendi Telegram'ını da bağladıysa onun adı yazılır.
- Not birine atanınca o kişiye Telegram'dan haber gider. Sabah özeti her sohbet için ayrı açılıp kapatılabilir.

Sabah özeti her gün 09:00'da `odemetakip-notify.timer` ile gönderilir; elle denemek için: `python manage.py notify --force`.

---

## Arama motorları ve yapay zekâ botları

- `/robots.txt` tüm botlara `Disallow: /` döner; GPTBot, ClaudeBot, Google-Extended, PerplexityBot, CCBot gibi
  bilinen yapay zekâ tarayıcıları ayrıca adıyla engellenir.
- Her yanıtta `X-Robots-Tag: noindex, nofollow, noarchive, nosnippet, noimageindex, noai, noimageai`, her sayfada `noindex` meta etiketi vardır.
- Giriş sayfası dışındaki tüm içerik zaten oturum ister; botlar içeriği göremez.
- Cloudflare kullanıyorsanız ek olarak *Security → Bots → Block AI Scrapers and Crawlers* seçeneğini açabilirsiniz.

---

## Güvenlik

- Parolalar `werkzeug` (scrypt) ile hash'lenir; düz metin saklanmaz.
- Kaba kuvvet koruması: 15 dakikada aynı IP'den 10, aynı IP'den aynı kullanıcı adına 6, tüm IP'lerden aynı kullanıcı adına 30 hatalı deneme sonrası kilit. Sayaçlar veritabanında tutulur; sunucu yeniden başlasa da sıfırlanmaz. Kullanıcı adının var olup olmadığı yanıt süresinden anlaşılmaz.
- Şifre değişince / sıfırlanınca / hesap kapatılınca diğer cihazlardaki oturumlar kapanır; Ayarlar'da “diğer cihazlardan çıkış”.
- Tüm formlar ve API çağrıları CSRF jetonu ister. Girişten sonraki yönlendirme sadece site içine yapılır.
- Çerezler `HttpOnly`, `SameSite=Lax`, HTTPS'te `Secure`; HTTPS'te HSTS, sayfalarda `frame-ancestors 'none'` içeren CSP.
- Dekont ve ders dosyaları veri klasöründedir; içerik türü sunucunun kaydettiği uzantıdan belirlenir (dosya adıyla HTML çalıştırılamaz), sadece PDF ve resimler tarayıcıda açılır.
- CSV dışa aktarmada Excel formül enjeksiyonu etkisizleştirilir.
- Sayfalar arama motorlarına kapalıdır (`noindex`).

---

## Proje yapısı

```text
app/
  __init__.py      Uygulama fabrikası, CSRF, hata sayfaları, filtreler
  db.py            SQLite bağlantısı, şema kurulumu, otomatik geçişler
  schema.sql       Tablo tanımları
  auth.py          Giriş / çıkış, oturum kontrolü ve sürümü, giriş kilidi
  main.py          Özet sayfası, veliler, öğrenciler
  payments.py      Ödemeler, mesaj oluşturma, dekont, tamamlama
  commission.py    Komisyon sayfası, asistana yapılan ödemeler
  schedule.py      Haftalık program, dolu saatler, birleşik bloklar (JSON API)
  lessons.py       Ders kayıtları: işlenen konu, ödev, PDF/görsel
  portal.py        Veli / öğrenci portalı (ayrı giriş)
  access.py        Portal hesaplarını yönetme (personel tarafı)
  gcal.py          Google Takvim API senkronu (taslak)
  ics.py           Takvim aboneliği: .ics yayını ve Google iCal adresinden içe aktarma
  telegram.py      Butonlu Telegram botu, bağlantı kodları, sabah özeti
  files.py         Yüklenen dosyaları güvenli sunma
  notes.py         Ortak notlar (öğrenci, atanan kişi, tarih)
  reports.py       Ay / yıl / aralık raporları, CSV dışa aktarma
  audit.py         İşlem geçmişi kaydı
  notify.py        Telegram API çağrısı, ödeme özeti
  public.py        robots.txt, PWA manifest ve service worker
  settings.py      Ayarlar, taslaklar, kullanıcılar, yedekler
  backup.py        Yedek alma ve 100 MB sınırı
  utils.py         Para/tarih biçimleri, komisyon hesabı
  templates/       Jinja şablonları
  static/          CSS, JavaScript, html2canvas
deploy/            install.sh ve systemd servis dosyaları
docs/screenshots/  README görselleri
tests/             Uçtan uca testler
manage.py          Yönetim komutları
wsgi.py            gunicorn giriş noktası
```

---

## Yönetim komutları

| Komut | Açıklama |
|---|---|
| `python manage.py create-user <ad> [--name "Ad Soyad"]` | Yeni kullanıcı (şifre sorar) |
| `python manage.py set-password <ad>` | Şifre sıfırla |
| `python manage.py backup` | Elle yedek al (veritabanı + dekontlar) |
| `python manage.py notify [--force]` | Telegram sabah özetini bağlı sohbetlere şimdi gönder |
| `python manage.py telegram-bot` | Butonlu Telegram botunu çalıştır (systemd servisi bunu kullanır) |
| `python manage.py ics-sync` | Dış takvimden (Google iCal adresi) dolu saatleri içe aktar |
| `python manage.py gcal-sync` | Google Takvim senkronu (bağlı değilse bir şey yapmaz) |
| `python manage.py run [--port 5000]` | Geliştirme sunucusu |

Sunucuda komutları `odemetakip` kullanıcısıyla çalıştırın:
`cd /opt/odemetakip && sudo -u odemetakip .venv/bin/python manage.py <komut>`

---

## Testler

```bash
python -m unittest discover tests
```

Testler geçici bir veritabanıyla giriş, veli/öğrenci, ödeme, küsuratlı saat, kısmi ödeme ve veli bakiyesi, mesaj, dekont, komisyon, notlar, program ve birleşik bloklar, dolu saatler, işlem geçmişi, raporlar ve CSV'ler, Telegram botu (sahte API ile), takvim aboneliği (tekrarlayan etkinlikler dahil), güvenlik düzeltmeleri, robots/PWA ve yedekleme akışlarını uçtan uca dener.
