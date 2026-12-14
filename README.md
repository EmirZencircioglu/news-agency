# Finans, Bankacılık & Ekonomi Anlık Telegram Haber Ajanı

Türkiye ve küresel piyasalardaki güncel gelişmeleri, bankacılık ve sermaye piyasası duyurularını, aracı kurum teknik bültenlerini ve hazine/portföy haberlerini takip edip **Gemini API** ile en yalın Türkçeye dönüştüren ve her yeni haberi kaynakçasıyla birlikte **Telegram** üzerinden anlık ileten Python ajanı.

## Öne Çıkan Özellikler
- **5 Ana Odak Alanı:** Ekonomik Piyasalar, Bankacılık, Sermaye Piyasaları, Teknik Bültenler, Finans/Hazine & Portföy Yönetimi.
- **Türkiye + Global Kaynaklar:** Bloomberg HT, Anadolu Ajansı Ekonomi, Ekonomim, Dünya, Bigpara, Investing.com (TR/Global), TCMB/BDDK/SPK/KAP/Teknik Bülten hedefli akışlar, CNBC, MarketWatch, FED ve ECB.
- **Yalın Anlatım (Gemini API):** Karmaşık finans jargonunu sadeleştirir; İngilizce haberleri doğal Türkçeye çevirir; "Ne oldu?" ve "Kısaca Etki" özetini çıkarır.
- **Güvenilir Kaynakça:** Yayıncı adı, TSİ yayın saati ve orijinal haber bağlantısı LLM tarafından üretilmez; doğrudan ham veriden deterministik olarak eklenir.
- **Tekilleştirme ve Spam Koruması:** SQLite (`data/news_agent.db`) ile URL + başlık parmak izi tutar; ilk çalıştırmada eski haber yığınını otomatik görüldü sayıp sadece en güncel birkaç haberi iletir.
- **Telegram Kontrol Komutları:** `/durum`, `/son`, `/kaynaklar`, `/duraklat`, `/devam`, `/yardim`.

---

## Proje Yapısı

```text
Banka_Ekonomi_Güncel_Haber_Agent/
├── config/
│   └── sources.yaml         # Türkiye & Global haber kaynakları listesi
├── src/
│   ├── main.py              # CLI ve ana zamanlayıcı döngüsü
│   ├── config.py            # .env ve YAML yapılandırma yükleyici
│   ├── models.py            # Veri modelleri ve Gemini Pydantic şeması
│   ├── collector.py         # RSS/Atom toplayıcı, tekilleştirme, gövde zenginleştirici
│   ├── analyzer.py          # Gemini API filtreleme ve yalın özetleme
│   ├── formatter.py         # Telegram HTML mesaj ve kaynakça formatlayıcı
│   ├── telegram_bot.py      # Telegram mesaj gönderimi ve bot komutları
│   └── storage.py           # SQLite kalıcı durum ve tekilleştirme deposu
├── tests/                   # Birim testleri
├── .env.example             # Ortam değişkeni şablonu
├── Dockerfile               # Bulut dağıtımı için container tanımı
├── railway.toml             # Railway worker yapılandırması
└── requirements.txt
```

---

## Kurulum (Yerel Bilgisayar - Windows)

### 1. Sanal Ortam ve Bağımlılıklar
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. Telegram Botu ve Chat ID Oluşturma
1. Telegram'da `@BotFather` botuna `/newbot` yazarak yeni bir bot oluşturun ve size verilen **Bot Token**'ı alın.
2. Oluşturduğunuz bota Telegram'dan girip `Başlat` (`/start`) deyin.
3. Google AI Studio (<https://aistudio.google.com/apikey>) üzerinden ücretsiz/ücretli bir **GEMINI_API_KEY** alın.
4. `.env.example` dosyasını `.env` adıyla kopyalayıp içine `GEMINI_API_KEY` ve `TELEGRAM_BOT_TOKEN` değerlerini yazın:
   ```powershell
   Copy-Item .env.example .env
   ```
5. `TELEGRAM_CHAT_ID` değerini bilmiyorsanız `TELEGRAM_CHAT_ID` boşken veya `@userinfobot` kullanarak öğrenebilirsiniz (ayrıca `https://api.telegram.org/bot<TOKEN>/getUpdates` adresinden `"chat":{"id":...}` alanı da görülebilir).

### 3. Kaynakları ve Özetlemeyi Test Etme
Tüm haber kaynaklarının canlı olarak veri döndürdüğünü doğrulayın:
```powershell
python -m src.main --check-sources
```

Telegram'a mesaj atmadan, terminalde örnek özetleri görmek için kuru çalışma yapın:
```powershell
python -m src.main --dry-run --once --limit 3
```

Mevcut eski haberleri bildirim atmadan veritabanına "görüldü" olarak işlemek isterseniz (isteğe bağlı):
```powershell
python -m src.main --seed
```

### 4. Ajanı Sürekli Çalıştırma
```powershell
python -m src.main
```

---

## Telegram Komutları ve Asistan Kullanımı
Bot arka planda tüm kaynakları tarayıp SQLite arşivinde saklar. Varsayılan olarak **Sessiz Arşiv (`silent`)** modunda çalışır (anlık bildirim atmaz; `/mod` ile istediğiniz an `Sadece Kritik` veya `Orta + Kritik` seviyesine geçebilirsiniz) ve günde iki kez (`09:00` ve `18:30 TSİ`, `DIGEST_TIMES`) toplu bülten olarak özetlenir.

**Doğrudan Soru-Cevap:** Bot sohbetine normal bir cümle yazarak arşivden yanıt ve kaynakça alabilirsiniz (ör. *"Bugün bankacılıkta ne oldu?"*, *"THYAO KAP bildirimleri nedir?"*).

**Komutlar:**
- `/menu` — Tıklanabilir hızlı erişim butonları
- `/ozet` — Son 12 saatin genel piyasa & KAP özeti
- `/kap` — Son BIST30 ve kritik KAP bildirimleri
- `/ara <kelime>` — Arşivde hisse/konu arama (ör. `/ara THYAO`)
- `/kategori` — Kategoriye göre haber listeleme
- `/mod` — Anlık bildirim modunu değiştir (`critical`, `all`, `silent`)
- `/durum` — Aktif/duraklatıldı durumu, mod, kaynak sayısı ve istatistikler
- `/son` — Arşive eklenen son haberlerin bağlantılı listesi
- `/kaynaklar` — Takip edilen Türkiye ve Global kaynaklar
- `/duraklat` / `/devam` — Akışı geçici olarak durdur / başlat
- `/yardim` — Yardım ve komut listesi

---

## Kaynak Ekleme / Düzenleme
`config/sources.yaml` dosyasına yeni bir RSS kaynağı ekleyebilir veya `enabled: false` yaparak istemediğiniz kaynağı kapatabilirsiniz. Kod değişikliği gerekmez.

---

## Buluta Taşıma (7/24 Ücretsiz Çalıştırma — Render.com)
Proje `render.yaml` Blueprint, `Dockerfile`, `/health` HTTP sağlık sunucusu ve kalıcı bulut **PostgreSQL (`DATABASE_URL`)** desteği ile doğrudan **Render.com Free Tier** (kredi kartı gerekmez, ayda 750 saat ücretsiz) üzerinde 7/24 çalışmaya hazırdır:

1. **Render.com** hesabınızla giriş yapıp **New + → Blueprint** seçin ve `EmirZencircioglu/news-agency` deposunu bağlayın.
2. Render `render.yaml` dosyasını otomatik okuyup ücretsiz Docker Web Service (`news-agency-worker`) oluşturacaktır. Gizli ortam değişkenlerini girin:
   - `GEMINI_API_KEY`
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
   - `DATABASE_URL` *(Opsiyonel ama önerilen: Ücretsiz **Neon.tech** veya **Supabase** PostgreSQL bağlantı adresi; girerseniz arşiv restart'larda hiç sıfırlanmaz. Boş bırakırsanız yerel SQLite kullanır.)*
3. **7/24 Uyanık Tutma (Uyku Modunu Önleme):**
   - Render ücretsiz servisleri 15 dk trafik gelmezse uykuya alır. Ücretsiz **[cron-job.org](https://cron-job.org)** veya **[UptimeRobot](https://uptimerobot.com)** üzerinden her **10 dakikada bir** `https://<servis-adiniz>.onrender.com/health` adresine `GET` veya `HEAD` pingi tanımlayın. Böylece ajan 7/24 uyanık kalır.

### Alternatif: Railway / Docker
İsterseniz `Dockerfile` + `railway.toml` ile herhangi bir Docker sunucusunda veya Railway'de `/data` Volume (`DB_PATH=/data/news_agent.db`) bağlayarak da çalıştırabilirsiniz.
