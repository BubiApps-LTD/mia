# MIA (Mobile Intelligence Agent): Ürün ve Sistem Blueprint'i (v1)

> **Sürüm:** v1 taslak · **Tarih:** 2026-10-30 · **Sahip:** BUBIAPPS BILGI TEKNOLOJILERI ARGE LTD. STI. (GitHub: `BubiApps-LTD`) · **Lisans:** AGPL-3.0 · **Durum:** Ürün sahibinin gözden geçirmesini bekliyor. Onaydan sonra İngilizceye çevrilip dondurulur ve `blueprint-system` skill'inin girdisi olur.
>
> **v1.1 (2026-10-30):** İki bağımsız inceleme (GPT-6.1-Sol / Codex ve Claude Sonnet 5.5) sonrası 29 düzeltme ve CLA kararı işlendi. Değerlendirme kaydı: `review/degerlendirme.md`.
>
> Bu belge kayıpsız şekilde `docs/` ağacına, ADR'lere, değişmezlere, faz ve iş listesine ve makine kapılarına dönüştürülmek için yazıldı. İçindeki her ürün kararı ürün sahibiyle tek tek netleştirildi (§0.5). Dış API'ler hakkındaki her teknik bilgi 2026-10-30'da resmî kaynaklardan doğrulandı (§29). Doğrulanamayanlar spike olarak işaretlendi (§26).

---

## 0. Belge hakkında

### 0.1 Amaç

MIA'yı, tek kişilik bir ekibin (ürün sahibi ve yapay zekâ ajanları) otonom geliştirebileceği bir sisteme çevirmek için gereken her şey bu belgede: ürün tanımı, felsefe ve kapsam sınırı, veri modeli, her veri kaynağının gerçek API davranışı, MCP sözleşmesi, yazma işlemlerinin güvenlik modeli, kurulum ve işletim, fazlar, kabul kriterleri ve makineyle zorlanacak kurallar.

**En önemli amaçlar:**

1. **MIA bir veri katmanıdır, analist değildir.** Ajanlar zamanla kendiliğinden metrik, skor ya da tahmin eklemeye kayabilir. Bunu değişmez (U-01) ve kapı (`metrics:guard`) olarak engelliyoruz.
2. **Hiçbir reklam hesabına insan onayı olmadan dokunulmaz.** Onay yolu tektir, yalnızca paneldedir ve makineyle zorlanır (U-02, S-05).
3. **Kullanıcının verisi kullanıcıda kalır.** Telemetri yoktur; dışarıya giden her istek izin listesindedir (U-05).
4. **Self-host kolaydır.** Tek container, tek veri klasörü, 15 dakikada ilk veri (J-01).

### 0.2 Kimlik (ID) kuralları

| Önek | Anlamı | Örnek |
|---|---|---|
| `U-xx` | Ürün değişmezi | U-01 |
| `S-xx` | Güvenlik değişmezi | S-02 |
| `T-xx` | Teknik değişmez | T-03 |
| `V-xx` | Veri değişmezi (saklama, sürüm, zaman, para) | V-02 |
| `D-xx` | Karar (her biri bir ADR tohumu) | D-07 |
| `J-xx` | Kullanıcı yolculuğu; uçtan uca kabul akışı | J-04 |
| `Q-xx` | Temel soru (MIA verisiyle cevaplanabilmesi gereken soru) | Q-03 |
| `C-xx` | Veri kaynağı (connector) | C-04 |
| `SP-xx` | Spike: uygulamadan önce doğrulanması gereken varsayım | SP-05 |
| `M-xx` | Manuel iş (dış yetki ya da ürün sahibinin yapacağı iş) | M-03 |
| `R-xx` | Risk | R-02 |
| `P0…P12` | Faz | P4 |

### 0.3 Kaynak önceliği

Çelişki olduğunda geçerli olan sıra:

1. Ürün sahibinin açık talimatı
2. Güvenlik (`S`), ürün (`U`) ve veri (`V`) değişmezleri
3. ADR'ler
4. `TODO.md`
5. `AGENTS.md`
6. `docs/`
7. Bu dondurulmuş blueprint

Çelişkide sessizce seçim yapılmaz; ya ADR ya da TODO işi açılır.

### 0.4 Bu belgede bilinçli olarak olmayanlar

- **Takvim, tarih, süre tahmini yok.** Fazlar yalnızca bağımlılık sırasına göre dizildi.
- **Model ve hesap adı yok.** Hangi ajanın hangi işi yapacağı `/faz` workflow'unda yaşar.
- **Metrik formülü yok.** ROAS, LTV, CPI gibi tanımlar MIA'nın işi değil (U-01). Belgede yalnızca ham verinin nerede durduğu anlatılır.
- **Atıf kurulum tarifi yok.** Meta Install Referrer, AdServices ya da kimlik eşleştirme için hazır kod tarifleri sunulmaz. MIA veriyi sunar; eksikleri ajan, bağlı repoyu ve güncel resmî kaynakları inceleyerek bulur ve kullanıcıya önerir (D-09).

### 0.5 Bu belge nasıl üretildi

Konuşma dizisinde sırasıyla şunlar yapıldı:

1. Pazar ve araç araştırması: Supermetrics ve alternatifleri, resmî ve topluluk MCP sunucuları, açık kaynak ETL araçları.
2. BigQuery maliyet analizi.
3. Açık kaynak ürün fikrinin değerlendirmesi.
4. Ürün sahibiyle 4 soru turu (16 karar).
5. 4 paralel araştırma: reklam ağları; store ve gelir platformları; analitik, reklam geliri ve MMP; MCP, DuckDB ve GitHub. Toplam 230'dan fazla resmî doküman çağrısı yapıldı.

Ürün sahibinin kararları:

| Konu | Karar |
|---|---|
| Ad | MIA (Mobile Intelligence Agent). Bir ulusal istihbarat servisinin baş harfleri kullanılmaz (ABD 50 U.S.C. §3513, marka tescili, platform incelemeleri, güven mesajı). |
| Yayın | Açık kaynak, `BubiApps-LTD` altında. Önce özel repo; v1 kendi uygulamalarımızda çalışınca herkese açılır. |
| Lisans | AGPL-3.0 + CLA (ileride ücretli hosted/kurumsal sürüm kapısı açık) |
| Veri yeri | Kullanıcının kendi kurulumundaki yerel veritabanı. BigQuery zorunlu değil; yalnızca isteğe bağlı bir köprü. |
| Veritabanı seçimi | Ajana bırakıldı → DuckDB + Parquet + SQLite (D-03) |
| Firebase | Kaynaklardan ayrı ayrı çekilir: GA4 Data API (standart mod) ve isteğe bağlı BigQuery köprüsü (derin mod). MIA SDK'sı yoktur. |
| Sohbet | Yalnızca MCP. Panelde sohbet ve LLM yoktur. |
| Hesaplama | **MIA hesaplama yapmaz.** Metrik, sinyal, skor, tahmin ve projeksiyon yoktur. MIA bir veri ambarı ve giriş-çıkış noktasıdır. |
| Bildirim | Yoktur |
| Yazma | v1'de onaylı yazma: durdur/başlat, bütçe, teklif/hedef, keyword ve ülke |
| Atıf | Hazır tarif yok. Ajan repoyu denetler, güncel kaynakları arar, kullanıcıya önerir. |
| Kullanıcı modeli | Tek kişi (rol yok) |
| Proje izolasyonu | Ana birim **proje**dir (ör. "Twitter Video Downloader"). Her projenin kendi uygulamaları (iOS/Android), veri kaynakları, repoları ve kampanyaları vardır. Ajan önce projeyi bulur, sonra yalnızca o projenin verisiyle çalışır (§3.4, U-09). |
| Ek kaynaklar (v1) | AdMob, AppLovin MAX, AppsFlyer/Adjust/Tenjin, Adapty/Superwall |
| Dil | Repo içindeki her şey İngilizce. Bu Türkçe taslak onaydan sonra çevrilir. |
| Web sitesi | getmia.dev (landing ve dokümantasyon) |

### 0.6 Sözlük

| Terim | Anlamı |
|---|---|
| **Ajan (agent)** | Kullanıcının kendi yapay zekâ istemcisi: Claude Code, Claude Desktop/claude.ai, ChatGPT, Cursor, Codex, Gemini CLI… MIA'ya MCP ile bağlanır. Bütün analiz ve hesaplama ajandadır. |
| **Proje (project)** | Kullanıcının ürünü; izolasyon birimi. Örnek: "Twitter Video Downloader". Bir projede bir veya daha çok uygulama (iOS, Android), kendi veri kaynakları, repoları ve kampanyaları olur. Takma adları vardır ("tw", "twitter indirici"). |
| **Uygulama (app)** | Projenin tek platformdaki yayını: iOS uygulaması veya Android uygulaması. |
| **Bağlantı (connection)** | Bir kaynağa ait kayıtlı kimlik bilgisi. **Hesap düzeyi** (birçok projeyi gören: App Store Connect, Google Play, Meta, Google Ads…) ya da **proje düzeyi** (yalnızca bir projeyi gören: RevenueCat proje anahtarı, Adapty uygulama anahtarı…). |
| **Kaynak ataması (binding)** | Bir projenin bir bağlantıdan **hangi parçayı** kullandığı: hangi store uygulaması, hangi reklam hesabı ve kampanyalar, hangi RevenueCat projesi, hangi GA4 mülkü. Proje izolasyonu atamalar üzerinden çalışır. |
| **Kaynak (source / connector)** | Verinin çekildiği dış sistem: RevenueCat, Meta Ads… Kodda `connector`. |
| **Akış (stream)** | Bir kaynağın tek bir veri türü. Örnek: `meta.insights_daily_country`. |
| **Çekim (pull)** | Bir akışın bir zaman penceresi için tek seferlik okunması. Her çekimin `pulled_at` damgası vardır. |
| **Ham katman (raw)** | Kaynaktan gelen verinin değiştirilmemiş Parquet kopyası. Kaynağın kendi verisi; append-only. |
| **Normalize katman (core)** | Ham veriden türetilen ortak şema: tipler, birimler, zaman, kimlikler. **Hesaplama içermez** (§3.2). |
| **Geçmiş katmanı (hist)** | Her çekimin sürümlü kopyası (gerçekler) ve varlıkların değişim tarihçesi (SCD2). |
| **Bağlantı katmanı (link)** | Kaynaklar arası eşleştirme tabloları: kampanya → uygulama, kullanıcı kimlikleri, atıf iddiaları. |
| **Geriye dönük düzeltme (restatement)** | Kaynağın geçmiş günlerin rakamlarını sonradan değiştirmesi. Örnek: Meta 28 gün boyunca değiştirir. |
| **Düzeltme penceresi** | Bir akışın her çekimde geriye doğru yeniden okunan gün sayısı. |
| **SCD2** | "Slowly changing dimension type 2": bir varlığın her durum değişikliğinin `valid_from`/`valid_to` ile saklanması. |
| **Köken (provenance)** | Bir verinin hangi kaynaktan, hangi çekimle, hangi uyarılarla geldiği bilgisi. |
| **Öneri (proposal)** | Ajanın MCP üzerinden oluşturduğu, insan onayı bekleyen yazma işlemi. |
| **Koruma sınırı (guardrail)** | Kullanıcının belirlediği yazma limiti. Örnek: tek seferde bütçe en fazla %30 artabilir. |
| **Standart mod / derin mod** | Firebase verisinin GA4 Data API'den (toplu) ya da BigQuery köprüsünden (olay düzeyi) gelmesi. |
| **Demo modu** | Kimlik bilgisi olmadan sentetik veriyle çalışan kurulum. Hem tanıtım hem test içindir. |
| **tROAS / ROAS / LTV / CPI** | Ajanın hesapladığı metrikler. MIA bunları hesaplamaz; yalnızca gerekli ham veriyi sunar. |
| **SKAN** | Apple SKAdNetwork: iOS'ta kullanıcı bazında olmayan, toplu atıf. |
| **MMP** | Mobile measurement partner: AppsFlyer, Adjust, Tenjin. |

---

## 1. Ürün özeti

### 1.1 Ad, slogan, tek cümle

- **Ad:** MIA (Mobile Intelligence Agent)
- **Slogan (taslak):** *"All your app growth data. One MCP. Your server."*
- **Tek cümle:** MIA, mobil uygulama geliştiricilerinin reklam, gelir, store, analitik ve kod verisini kendi sunucularında tek bir tarihli veritabanında toplayan ve bunu herhangi bir yapay zekâ ajanına tek bir MCP üzerinden açan, ajanın önerdiği reklam değişikliklerini de insan onayıyla uygulayan açık kaynak bir veri katmanıdır.

### 1.2 Beş vaat

1. **Veriniz sizde kalır.** Kurulum sizin sunucunuzda çalışır. Telemetri yoktur. MIA hiçbir veriyi BubiApps'e ya da üçüncü bir tarafa göndermez. **Dürüst not:** Ajanınız bir bulut LLM'iyse, ajanın sorguladığı sonuçlar o sağlayıcıya gider. Bunu siz seçersiniz; kişisel ve kısıtlı alanların MCP'de gösterilip gösterilmeyeceğini de alan bazında siz belirlersiniz (S-10).
2. **Her şey tek yerde, tarihiyle.** Reklam, gelir, store, analitik ve reklam geliri verisi geçmişiyle birlikte saklanır. Kaynak geçmiş rakamları değiştirse bile eski sürümler kaybolmaz.
3. **Tek MCP, her ajan.** Claude, ChatGPT, Cursor, Codex: hepsi aynı veriye aynı araçlarla erişir.
4. **Ajan önerir, siz onaylarsınız, MIA güvenle uygular.** Limitli, denetim kayıtlı ve geri alınabilir yazma işlemleri.
5. **Kodu da görür.** Her uygulama GitHub reposuna bağlanır; ajan veri ile kodu birlikte inceleyebilir.

### 1.3 Kime

- **Birincil:** Birden fazla mobil uygulaması olan indie geliştiriciler ve küçük stüdyolar. RevenueCat/Adapty/Superwall kullanan, Firebase'li, Google Ads, Meta, Apple Ads ve TikTok'ta reklam veren, Claude Code gibi bir ajanla çalışan ekipler. BubiApps'in kendisi ilk kullanıcıdır.
- **İkincil:** Büyüme danışmanları ve tek kişilik pazarlama operatörleri. Kendi kurulumlarında birkaç müşteri uygulamasını yönetirler; ama çok kiracılı yapı v1'de yoktur (D-06).
- **Kime değil:** Kurumsal BI ekipleri, MMP'nin yerine geçecek atıf motoru arayanlar, LLM'siz hazır dashboard isteyenler.

### 1.4 MIA ne değildir

- Bir analiz aracı ya da dashboard değildir. Metrik hesaplamaz, grafik panosu sunmaz (U-01).
- Bir MMP ya da atıf motoru değildir. Kaynakların bildirdiği atıf iddialarını olduğu gibi saklar ve aralarında hakemlik yapmaz.
- Bir SDK değildir. Uygulamalara kod eklemez, olay toplamaz.
- Bir sohbet uygulaması değildir. İçinde LLM yoktur.
- Bir bildirim ya da uyarı sistemi değildir.
- Kampanya oluşturma veya kreatif üretme aracı değildir. Yazma işlemleri §12.2'deki listeyle sınırlıdır.
- Barındırılan bir SaaS değildir (v1).

### 1.5 Sahiplik ve lisans

- **Telif sahibi:** BUBIAPPS BILGI TEKNOLOJILERI ARGE LTD. STI.
- **Repo:** `github.com/BubiApps-LTD/mia`. Önce özel; P12'de herkese açılır.
- **Lisans:** AGPL-3.0-only. Gerekçe: herkes ücretsiz kurar ve kullanır, ama biri MIA'yı kapalı bir bulut hizmetine çevirirse kodunu açmak zorunda kalır. BubiApps'in ileride kendi barındırılan sürümünü yapma kapısı açık kalır.
- **Katkı modeli: CLA** (Contributor License Agreement; ürün sahibi kararı, D-17). Ürün sahibi ileride ücretli bir sürüm planlıyor: yıldız sayısı yükselirse barındırılan (hosted) MIA ve/veya ekip/kurumsal özellikler. CLA, dış katkılar dahil kodu ticari lisansla da sunabilmeyi sağlar. İlk dış PR'dan **önce** CLA botu (CLA Assistant) kurulur (M-13); CLA'sız PR merge edilmez.
- **Marka:** "MIA" kelimesinin tek başına tescili zor. "MIA – Mobile Intelligence Agent" ifadesi ve logo için marka araştırması önerilir (M-09).

---

## 2. Pazar araştırması: kararları etkileyen bulgular

### 2.1 Talep sinyalleri

- Tek commit'lik bir taslak olan `iosdevmax/mobile-ads-agent` (Google Ads + Apple Ads + RevenueCat + Firebase/BigQuery, Claude Code slash komutları) kısa sürede 50 yıldız aldı. İnsanlar tam olarak bu birleşimi arıyor.
- Ücretli bir ürün olan Supermetrics, Nisan 2026'da kendi MCP sunucusunu çıkardı. Pazar lideri "ajana veri" yönüne dönüyor.
- Platformlar tek tek resmî MCP sunucusu yayınlıyor: Google Ads (salt okunur, GAQL), Meta Ads (Nisan 2026, açık beta), RevenueCat, Google Analytics (deneysel), BigQuery. Ajanla reklam yönetimi ana akım oldu.

### 2.2 Rekabet haritası

| Seçenek | Ne yapar | Eksik |
|---|---|---|
| Supermetrics, Windsor, Funnel, Coupler | Çok kaynaklı pazarlama verisi, artık MCP de var | Ücretli; veri üçüncü tarafın sunucusundan geçer; mobile özel değil (store, RevenueCat, kod yok) |
| Platformların resmî MCP'leri | Tek platform | Kaynaklar arası birleştirme yok; "Meta'daki şu reklam setinin 7. gün geliri" sorusu cevaplanamaz |
| Topluluk MCP'leri (ASA, TikTok, ASC) | Tek platform | Çoğu düşük bakımlı; birleştirme yok |
| Airbyte, dlt | Genel ETL | Mobile özel şema, MCP, onaylı yazma ve kod bağlamı yok; Airbyte'ın self-host kurulumu ağır |
| mobile-ads-agent | Fikir olarak en yakını | Tek commit; BigQuery ve Google Cloud zorunlu; kaynak kapsamı dar |
| MMP'ler (AppsFlyer, Adjust, Tenjin) | Atıf + maliyet | Ücretli katmanlar; veri onların sunucusunda; MCP yok; kod yok |

### 2.3 Konumlandırma

**"Self-hosted, mobile-native, MCP-first growth data layer."** MIA, açık kaynak tarafında rakibi olmayan tek ürün kategorisini doldurur: mobil uygulamaya özel, kendi sunucunda çalışan, ajana tek MCP ile açılan ve onaylı yazma yapabilen bir veri katmanı.

### 2.4 Neden şimdi

- MCP 2026-07-28 spesifikasyonuyla durumsuz ve olgun hale geldi. Bütün büyük istemciler uzak MCP destekliyor.
- Google Ads developer token zorunluluğunu 2026-09-09'da kaldırdı. Kendi hesabına bağlanmak kolaylaştı.
- Meta, kendi hesabını yönetenler için App Review gerektirmiyor (Standard erişim).
- DuckDB 2.0 LTS (2026-10-21) tek dosyada sunucu gerektirmeyen ciddi bir analitik motoru sağlıyor.
- Ajanlar kod okuyabiliyor. Veri ile kodu aynı bağlamda birleştirmek ilk kez pratik.

### 2.5 Araştırmanın bilinmeyenleri (ölçülerek kapatılacak)

- Self-host kurulumunda kullanıcıların en çok hangi kimlik bilgisi adımında takıldığı. Panel kurulum rehberlerinin önceliğini belirler; P11 pilotunda ölçülür.
- TikTok'un şirket onboarding süreci BubiApps için ne kadar sürüyor (SP-11).
- Apple Analytics Reports'un gerçek geçmiş derinliği (SP-06).

---

## 3. Ürün felsefesi ve kapsam sınırı

### 3.1 Tek cümlelik ilke

> **MIA veriyi çeker, saklar, birbirine bağlar, sunar ve onaylanmış değişiklikleri uygular. Yorumlamaz, hesaplamaz, önermez.**

Bütün analiz, karşılaştırma, hesaplama ve karar ajandadır. MIA'nın değeri verinin doğru, eksiksiz, tarihli, kökenli ve hızlı sorgulanabilir olmasıdır.

### 3.2 Normalizasyon ile hesaplama arasındaki çizgi

Bu ayrım bütün geliştirme boyunca tekrar tekrar sorulacağı için kesin tablo halinde verilir. `metrics:guard` kapısı ve kod incelemesi bu tabloya göre karar verir.

| İzinli (normalizasyon ve bağlama) | Yasak (hesaplama) |
|---|---|
| Tip dönüşümü: string → date, micros → decimal (ham değer de saklanır) | ROAS, LTV, ARPU, CPI, CPA, CTR, CVR, retention oranı, churn |
| Zaman damgalarını UTC'ye çevirmek; kaynağın yerel tarihini ve saat dilimini ayrıca saklamak | Kohort olgunluğu, D7/D30 gelir kümülatifleri |
| Para tutarını kaynağın para birimiyle saklamak ve **ayrı bir** döviz kuru tablosu sunmak | Kur çevrilmiş toplamlar (ajan çevirir) |
| Kaynakların kendi bildirdiği metrikleri olduğu gibi sunmak (`spend`, `installs`, `impressions`, platformun kendi `roas` alanı varsa ham haliyle, `vendor_reported` etiketiyle) | Skor, sinyal, anomali bayrağı, "ölçekle / kapat" etiketi |
| Tekrarlayan kayıtları ayıklamak; kaynağın düzeltmesini uygulamak (değiştirme kuralı: aynı kapsam için en yeni kaynak revizyonu geçerli, V-02) | Tahmin, projeksiyon, regresyon, istatistiksel güven |
| Varlık eşleştirme: kampanya → uygulama, store ID → uygulama, kullanıcı kimlikleri | Kaynaklar arası atıf hakemliği ("bu kullanıcıyı Meta getirdi" kararı) |
| Olay adlarını ve değerlerini kaynaktaki haliyle taşımak; enum'ları ortak sözlüğe eşlemek (ham değer de saklanır) | Bir tablo üzerinde `SUM/AVG/ratio` ile türetilmiş kolon üretmek (sorgu zamanında ajan yapar) |
| Operasyonel meta veri: son çekim zamanı, satır sayısı, hata, düzeltme penceresi | İş metriği içeren özet tablolar (`daily_roas` gibi) |

**Kaynağın kendi hesapladığı değerler:** RevenueCat Charts, GA4 huni raporu, Adapty analytics export gibi veriler kaynağın kendi ürünüdür. Ham veri gibi saklanır ve sunulur, ama her zaman `vendor_computed = true` etiketi taşır (D-10). MIA bunları birleştirmez, düzeltmez ve yeniden hesaplamaz.

### 3.3 Ajana rehberlik nerede biter

MCP sunucusunun `instructions` alanı ve isteğe bağlı MCP prompt'ları (§11.6) ajana nasıl çalışacağını anlatır: veri sözlüğünü oku, köken ve uyarılara bak, düzeltme pencerelerini hesaba kat, kohortların olgunlaşmadığını unutma, eşleşme sorunlarında repoyu ve güncel resmî kaynakları incele. Bunlar **yöntem rehberidir; hesap ya da hazır sonuç değildir.** Rehberlik metni kural tablosu, eşik değeri ya da sabit önerme cümlesi içermez.

---

### 3.4 Proje izolasyonu (U-09, D-21)

Kullanıcı ürünleriyle düşünür: "Twitter video indir projemde tROAS ne durumda?" MIA da böyle çalışır.

**Hiyerarşi:**

```
Proje: Twitter Video Downloader   (takma adlar: "tw", "twitter indirici")
├── Uygulamalar: iOS (com.bubi.twdl) · Android (com.bubi.twdl)
├── Veri kaynakları (atamalar)
│   ├── RevenueCat      → proje anahtarı (yalnızca bu proje)
│   ├── Firebase / GA4  → mülk 123456 (iOS + Android stream'leri)
│   ├── App Store       → hesap bağlantısı "BubiApps ASC" içinden bu uygulama
│   ├── Google Play     → hesap bağlantısı "BubiApps Play" içinden bu paket
│   ├── Meta Ads        → hesap bağlantısı "BubiApps BM" → ad account X → bu uygulamayı tanıtan kampanyalar
│   ├── Apple Ads       → hesap bağlantısı → bu uygulamanın kampanyaları
│   └── AdMob / MAX     → bu uygulamanın ad unit'leri
└── Repolar: example-org/clip-downloader (+ backend)
```

**Bağlantı ile atama ayrımı neden var:** Bazı kimlik bilgileri doğası gereği **birçok projeyi** görür. Örnekler: tek App Store Connect API anahtarı ekipteki bütün uygulamaları, tek Play service account'u bütün paketleri, tek Meta Business hesabı birçok uygulamanın kampanyalarını görür. Bunları her proje için yeniden girmek hem kullanıcıyı yorar hem de kaynak kotalarını boşa harcar (ASC anahtar başına saatte 3.500 istek, Google Ads günlük işlem kotası). Bu yüzden:

| Bağlantı türü | Kaynaklar | Kullanıcı ne yapar |
|---|---|---|
| **Proje düzeyi** (kimlik bilgisi yalnızca bir projeyi görür) | RevenueCat (proje anahtarı), Adapty (uygulama anahtarı), Superwall (uygulama), Firebase/GA4 (mülk), BigQuery köprüsü (dataset), Tenjin/AppsFlyer/Adjust uygulama kimlikleri | Projenin içinde "Add source" → anahtarı girer; bağlantı o projeye aittir |
| **Hesap düzeyi** (kimlik bilgisi birçok projeyi görür) | App Store Connect, Google Play, Google Ads, Meta Ads, Apple Ads, TikTok, AdMob, AppLovin MAX, MMP hesap token'ları, GitHub PAT | İlk kez bir projede eklerken bağlantı kurulur; sonraki projelerde "mevcut bağlantıyı kullan" seçilir ve yalnızca **bu projeye ait parça** (uygulama, reklam hesabı, kampanyalar) işaretlenir |

Kullanıcının gördüğü her zaman **projenin kendi kaynak listesidir.** Hesap düzeyi bağlantılar Settings altında ayrıca listelenir (anahtar değiştirme, süre sonu).

**Kampanya ataması:** Kampanyalar projeye otomatik atanır. Google Ads'te kampanyanın `app_id`'si, Meta'da `promoted_object` / store URL'si, Apple Ads'te `promotedObjectType = APPSTORE_APP` olan kampanyaların `promotedObjectId`'si (uygulamanın Adam ID'si; reklam hesabı kapsamında), TikTok'ta `app_id` kullanılır. Başka tanıtım türleri (ör. Apple Maps markaları) açıkça "desteklenmiyor" olarak saklanır. Otomatik atanamayan kampanyalar (ör. web trafiği kampanyaları) "Unassigned" listesine düşer ve kullanıcı elle atar. Atanmamış kampanyanın verisi hiçbir projeye karışmaz.

**İzolasyonun anlamı:**

- `project_id` ham veriye **yazılmaz**; `core`'da modelleme sırasında atamalarla (`core.project_bindings`, `link.campaign_app`) hesaplanır. Böylece bir kampanya sonradan başka projeye atanırsa yeniden kurulumla geçmiş de doğru projeye taşınır (§8.4).
- MCP'de veri araçları **proje kapsamında** çalışır. Ajan önce `project_resolve("twitter video indir")` ile projeyi bulur; sonraki bütün çağrılar o projeyle sınırlanır (§11.4, §11.5).
- Yazma önerisi yalnızca **o projeye atanmış** varlıklarda yapılabilir. Başka projenin kampanyasına öneri reddedilir (§12.1).
- Portföy soruları ("hangi projem en iyi gidiyor?") mümkündür, ama ajan bunu açıkça `scope: "portfolio"` ile ister. Proje kapsamlı token'larda bu kapsam yoktur.
- MCP token'ı isteğe bağlı olarak tek bir projeyle sınırlanabilir (ör. bir danışmana yalnızca bir proje açmak).

## 4. Kullanıcı yolculukları (uçtan uca kabul akışları)

Her yolculuk bir senaryo testidir (§19.2). "Kabul" sütunu makineyle ya da pilot sırasında insanla doğrulanır.

| # | Yolculuk | Adımlar | Kabul |
|---|---|---|---|
| J-01 | **Kurulum ve ilk veri** | `docker compose up` → panelde yönetici şifresi → ana anahtar yedekleme uyarısı → demo modu ya da ilk kaynak → MCP bağlantı bilgisinin kopyalanması → Claude Code'dan ilk sorgu | Temiz makinede demo moduyla 5 dakikada, gerçek tek kaynakla 15 dakikada ilk sorgu cevabı (büyük kaynaklarda önce son 30 gün; geri kalan geçmiş arka planda) |
| J-02 | **Kaynak bağlama** | Kaynak kartı → resmî konsola giden adım adım kimlik bilgisi rehberi → bilgileri gir → bağlantı testi → hesap ve uygulama keşfi → akışları seç → geçmiş veri çekimi başlar | Her kaynak için başarılı test ve ilerleme göstergesi; hatada anlaşılır neden ve düzeltme bağlantısı |
| J-03 | **Proje oluşturma** | "New project" → ad ve takma adlar → uygulamalar (iOS/Android; hesap bağlantısından seçilir veya bundle/paket adı girilir) → proje kaynakları (proje düzeyi anahtar gir ya da mevcut hesap bağlantısından bu projenin parçasını seç) → kampanyalar otomatik atanır, kullanıcı kontrol eder → GitHub reposu | İkinci projede hesap bağlantıları yeniden girilmez; atanmamış kampanyalar "Unassigned"da; elle atama kalıcı |
| J-04 | **"Twitter video indir projemde tROAS ne?"** | Ajan `project_resolve` → (proje kapsamında) `catalog_*` → `sql_query` (harcama + gelir + atıf tabloları) → kendisi hesaplar ve kökeni açıklar | Ajan cevabında kullandığı tabloları, tazelik bilgisini ve uyarıları gösterebilir (U-03) |
| J-05 | **Kapat / ölçekle önerisi ve uygulama** | Ajan analiz eder → `live_entity_get` ile güncel durum → `actions_propose` (gerekçe + kanıt sorguları) → panelde onay → yürütme → geri okuma ile doğrulama → denetim kaydı | Onaysız yürütme imkânsız; onaydan sonra durum değişmişse işlem "bayat" olur ve iptal edilir; başarı geri okumayla kanıtlanır |
| J-06 | **Huni kırılması** | **Standart mod:** Ajan GA4 huni raporu ister (`source_query_ga4`; toplu, kullanıcı kimliği yok) ve bunu RevenueCat'in toplu satın alma adımlarıyla **toplu düzeyde** karşılaştırır; kullanıcı bazında birleştirme yapılamaz (`meta.capabilities` bunu söyler). **Derin mod:** olay tablosu ile RevenueCat olayları kullanıcı kimliğiyle birleştirilebilir → kırılma adımını bulur → repoda ilgili ekranın kodunu okur (`repo_search`/`repo_read`) → değişiklik önerir | Ajan kod dosyası ve satır referansıyla cevap verebilir |
| J-07 | **Ülke ve keyword fırsatı** | Ajan ülke bazında store, gelir ve reklam verisini; Apple Ads arama terimi ve gösterim payı verisini sorgular → kendisi değerlendirir → isterse `targeting_countries`/`keywords_add` önerisi oluşturur | Gerekli veri ülke kırılımıyla mevcut; öneri J-05 akışından geçer |
| J-08 | **Atıf eksiği** | Ajan bağlantı tablolarında eşleşmeyen kullanıcı oranını kendisi hesaplar → repoyu inceler (ör. Meta Install Referrer okunmuyor) → güncel resmî dokümanı arar → kullanıcıya düzeltme talimatı verir | MIA tarafında: bağlantı tabloları ve kaynak alanları eksiksiz; `instructions` bu davranışı tarif ediyor |
| J-09 | **Kimlik bilgisi süresi doldu** | Çekim hatası → panelde kaynak kartı kırmızı → `mia_overview` ve `sync_status` bayat veriyi ve nedeni bildirir → kullanıcı yeniler → kaçırılan pencere otomatik yeniden çekilir | Boşluk kalmaz (düzeltme penceresi + boşluk taraması) |
| J-10 | **Yedek, geri yükleme ve yükseltme** | `mia backup` → yeni makinede `mia restore` → yeni sürüm imajı → açılışta otomatik yedek + migration | Ham veri kaybı sıfır; migration başarısızsa önceki sürüme dönülebilir |
| J-11 | **Geçmiş durumu sorgulama ("as of")** | Ajan "15 gün önceki çekime göre o günün harcaması neydi" ya da "bütçe ne zaman değişti" diye sorar → `hist` tabloları veya `sql_query(as_of=…)` | Sürümler ve SCD2 kayıtları eksiksiz |
| J-12 | **Proje izolasyonu** | Ajan A projesinde çalışırken B projesinin verisini sorgulamaya ya da B'nin kampanyasına öneri vermeye çalışır | Sorgu yalnızca A'nın verisini döndürür; öneri reddedilir; proje kapsamlı token'la portföy kapsamı istenemez |

---

## 5. Temel soru seti ve veri kapsama matrisi

Ürün sahibinin MIA'dan beklediği sorular aşağıda. MIA bunları **cevaplamaz**; ajanın cevaplayabilmesi için gereken veriyi eksiksiz sunar. P11 pilotunun kabulü bu matrise göre yapılır.

| # | Soru (ajanın cevaplayacağı) | Gerekli MIA verisi | Kaynaklar |
|---|---|---|---|
| Q-01 | Şu anki tROAS'ım ne (uygulama, platform, ülke bazında)? | `core.ad_perf_*_daily` (harcama), `core.revenue_events` (gelir), `link.attribution_claims`, `core.ad_revenue_*`, `core.fx_rates` | Reklam ağları, RevenueCat/Adapty/Superwall, AdMob/MAX, MMP |
| Q-02 | Hangi reklam setlerimin ROAS'ı büyüyor, hangilerininki düşüyor? | Q-01 + günlük seri + `hist.ad_entity_changes` ve `core.ad_change_events` (bütçe ve teklif değişikliğinin zamanı ve kimin yaptığı) | Aynı |
| Q-03 | Hangi reklamları kapatmalı, açmalı, ölçeklemeliyim? | Q-02 + `core.creatives`, `core.ad_creative_map`, asset performansı, `core.ad_sets` yapılandırması (öğrenme durumu, optimizasyon olayı) + güncel canlı durum (`live_entity_get`) | Reklam ağları |
| Q-04 | Mevcut verilere göre hangi ülkeye reklam çıkmalıyım? | Ülke kırılımlı store verisi (görüntülenme, indirme, dönüşüm), ülke bazında gelir, organik ve ücretli ayrımı, reklam harcaması olan ülkeler | ASC Analytics, Play bucket, RevenueCat, GA4, reklam ağları |
| Q-05 | Hangi keyword'e çıkmalıyım? | Apple Ads keyword ve arama terimi raporları, gösterim payı, **kampanya dışı arama terimi popülerliği** (`core.asa_search_term_popularity`), keyword bazında atıflı gelir (RevenueCat `$appleAds*` alanları) | Apple Ads, RevenueCat |
| Q-06 | Hunim nerede kırılıyor? | GA4 huni ve olay raporları (standart mod) ya da `core.firebase_events` (derin mod); RevenueCat deneme → ödeme → yenileme olayları; paywall olayları (Superwall/Adapty) | GA4/BigQuery, RevenueCat/Adapty/Superwall |
| Q-07 | Şunu değiştirirsek (fiyat, paywall, onboarding) dönüşüm iyileşir mi? | Q-06 + `hist.product_prices`, `hist.offerings`, `hist.paywall_config`, `core.experiment_enrollments`, `hist.app_builds` (sürüm ↔ commit) + **repo kodu** | RevenueCat, Superwall/Adapty, GitHub |
| Q-08 | Atıfım sağlıklı mı, hangi kullanıcılar eşleşmiyor? | `link.user_identity`, `link.attribution_claims`, kaynakların atıf alanları + repo kodu | Hepsi + GitHub |

**Bilinen veri sınırları** (ajanın `instructions` üzerinden bilmesi gerekenler):

- iOS'ta Meta ve TikTok için kullanıcı bazında atıf **çoğunlukla** yoktur; ama bu kesin değildir: Meta'nın Advanced Mobile Measurement (AMM) programı MMP üzerinden, onay ve sözleşmeye bağlı olarak cihaz/olay düzeyi veri sağlayabilir. MIA bunu kaynak bazında bir **kullanılabilirlik tablosu** olarak tutar (`meta.capabilities`: kullanılamaz / kısıtlı / gözlenen / sağlayıcı modellemesi; etkin tarih ve ölçüm yöntemiyle).
- GA4 standart modu kullanıcı bazında birleştirme yapamaz; AdMob raporları kampanya veya kohort bazında reklam geliri vermez (derin modda Firebase `ad_impression` olayları ya da MAX user-level verisi gerekir). Bu sınırlar `meta.capabilities`te soru türü bazında yazılıdır.
- Apple Analytics verileri gizlilik eşiği nedeniyle 5 kullanıcıdan az satırları düşürür ve gürültü ekler.
- GA4 Data API eşikleme ve "(other)" satırı uyarıları taşır.
- App Store keyword sıralaması (ASO) API ile sunulmaz; MIA'da yoktur.

---

## 6. MVP (v1) kapsamı

### 6.1 v1'de var

- Tek Docker imajı: arka uç, MCP sunucusu, panel, zamanlayıcı ve CLI.
- §10'daki 17 kaynağın hepsi (C-01…C-17). TikTok yalnızca şirket hesabı olan kullanıcılar içindir (§10.13).
- Ham (Parquet) + normalize (DuckDB) + geçmiş + bağlantı katmanları, veri sözlüğü.
- MCP: okuma araçları, sandbox'lı SQL, canlı varlık okuma, GA4 isteğe bağlı rapor, repo araçları, öneri araçları, isteğe bağlı prompt'lar.
- Onaylı yazma: 4 işlem ailesi × 4 reklam ağı (§12.2).
- GitHub repo bağlama ve okuma.
- Panel: kurulum sihirbazı, kaynaklar, uygulamalar, veri gezgini, onaylar, MCP, ayarlar.
- Demo modu (sentetik veri).
- Yedek, geri yükleme ve yükseltme.
- claude.ai ve ChatGPT için OAuth 2.1 desteği (P10).
- getmia.dev landing ve dokümantasyon (P12).

### 6.2 Kapsam dışı (v1'de yok)

| Konu | Neden | Ertelenmiş mi |
|---|---|---|
| Metrik, dashboard, skor, tahmin | U-01 | Hayır; felsefe gereği hiç olmayacak |
| Panelde LLM sohbeti | Ürün sahibi kararı | Hayır |
| Bildirim ve uyarı | Ürün sahibi kararı | Hayır |
| MIA SDK'sı ve olay toplayıcı | Ürün sahibi kararı | Hayır |
| Çok kullanıcı, roller, çok kiracılık | Ürün sahibi kararı (tek kişi) | Evet, §23.2 |
| Barındırılan (hosted) MIA | Lisans kapısı açık, v1 değil | Evet, §23.2 |
| Kampanya, reklam ve kreatif oluşturma | Risk ve kapsam | Evet, §23.2 |
| ClickHouse, Postgres veya BigQuery'yi ana depolama olarak kullanmak | D-03 | Evet, §23.2 |
| Unity Ads, ironSource, Mintegral gibi ek reklam ağları | Topluluk katkısı | Connector SDK ile açık |
| Hazır atıf kod tarifleri | D-09 | Hayır |

### 6.3 Ürün ve kullanım deneyimi değişmezleri

| # | Değişmez | Zorlama |
|---|---|---|
| U-01 | MIA iş metriği, skor, sinyal veya tahmin **hesaplamaz**. `core`, `link` ve `hist` katmanlarında türetilmiş iş metriği kolonu yoktur. Kaynağın kendi hesapladığı değerler `vendor_computed` etiketiyle ham sunulur. | `metrics:guard` (yasak kolon adı ve ifade kalıpları, warehouse SQL taraması) + inceleme kontrol listesi |
| U-02 | Hiçbir reklam hesabına, panelde kaydedilmiş ve işlem başına verilmiş bir insan onayı olmadan yazılmaz. MCP'de onay aracı yoktur. | `writes:guard` (yürütücü yalnızca onay servisinden çağrılabilir; statik import kontrolü) + senaryo testi |
| U-03 | Ajana sunulan her sonuç köken bilgisi taşır: kullanılan tablolar, son çekim zamanı, düzeltme penceresi, kaynak uyarıları. | `mcp:conformance` (çıktı şeması) |
| U-04 | Ham veri değiştirilmez ve silinmez (saklama politikası hariç). Normalize katman her zaman hamdan yeniden kurulabilir. | `warehouse:rebuild` testi |
| U-05 | Telemetri ve "eve telefon" yoktur. Dışarıya giden her HTTP isteği, connector'ın beyan ettiği alan adı izin listesinden geçer. Güncelleme kontrolü varsayılan olarak kapalıdır, isteğe bağlıdır. | `egress:test` |
| U-06 | Kurulum tek container ve tek veri klasörüyle çalışır. Ek servis (veritabanı sunucusu, kuyruk) gerekmez. | `verify:smoke` (temiz ortamda) |
| U-07 | Panel ve MCP dili İngilizcedir; repo içindeki her metin İngilizcedir. | `lang:check` (docs ve UI string'lerinde Türkçe karakter taraması) |
| U-08 | Kullanıcının kimlik bilgisi kaydedildikten sonra panelde de MCP'de de bir daha düz metin olarak gösterilmez. | Senaryo testi + S-01 |
| U-09 | Proje izolasyonu: her `core`/`hist`/`link` satırı modelde türetilmiş `project_id` taşır; MCP veri araçları, kaynakları, meta veri, örnek satırlar, hata mesajları ve önbellekler seçili proje dışındaki hiçbir veriyi döndürmez; yazma önerisi yalnızca projeye atanmış varlıklarda yapılabilir; portföy kapsamı açıkça istenir. | `isolation:test` + `scn_project_isolation` |

---

## 7. Sistem mimarisi

### 7.1 Genel bakış

```
                      ┌─────────────────────────── MIA container (tek süreç) ───────────────────────────┐
 Reklam ağları  ───►  │  Scheduler ─► Connector'lar ─► Lake writer ─► /data/lake (Parquet, append-only)  │
 Store'lar      ───►  │                                     │                                             │
 Gelir/paywall  ───►  │                                     ▼                                             │
 GA4 / BigQuery ───►  │                         Warehouse builder (SQL modelleri)                         │
 Reklam geliri  ───►  │                                     ▼                                             │
 MMP / FX       ───►  │                     /data/mia.duckdb  (core · hist · link · meta)                 │
                      │                                     ▲                                             │
 GitHub repoları ──►  │  Repo sync ─► /data/repos (shallow clone)                                         │
                      │                                     │                                             │
                      │  MCP server (/mcp) ◄────────────────┼──── Ajanlar (Claude, ChatGPT, Cursor…)      │
                      │  Panel API + React panel (/)  ◄─────┘──── Kullanıcı (tarayıcı)                    │
                      │  Action engine ─► (onaylı) yazma ─► Reklam ağları                                 │
                      │  State: /data/state.sqlite (ayarlar, şifreli sırlar, işler, öneriler, denetim)    │
                      └──────────────────────────────────────────────────────────────────────────────────┘
```

### 7.2 Bileşenler

| Bileşen | Sorumluluk | Not |
|---|---|---|
| **Scheduler** | Akışları takvime göre ve kaynak başına hız sınırına uyarak çalıştırır; geçmiş veri çekimini parça parça ilerletir; boşluk taraması yapar | Süreç içi asyncio; iş kuyruğu `state.sqlite` içinde (D-04) |
| **Connector'lar** | Kaynağa özgü kimlik doğrulama, keşif, çekim ve (varsa) yazma | Ortak sözleşme §9 |
| **Lake writer** | Çekim sonuçlarını Arrow → Parquet (ZSTD) olarak hive bölümlü klasöre atomik yazar; çekim manifestosu kaydeder | Yazma tamamlanmadan dosya görünmez (tmp → rename) |
| **Warehouse builder** | `warehouse/sql/` altındaki modelleri çalıştırarak `core`, `hist` ve `link` katmanlarını artımlı günceller | Model başına bağımlılık grafiği; yalnızca değişen bölümler yeniden kurulur |
| **Catalog** | Veri sözlüğü: her tablo ve kolonun açıklaması, tanecikliği (grain), anahtarları, kaynakları, düzeltme penceresi, uyarıları | `warehouse/catalog/*.yaml` → `meta.*` |
| **MCP server** | Ajan arayüzü; MCP spec 2026-07-28 (+ 2025-11-25 uyumluluğu), streamable HTTP | §11 |
| **Query worker** (ayrı süreç) | Ajan SQL'ini, yazıcının yayımladığı salt okunur **veri kuşağı** (generation) üzerinde, kendi DuckDB örneği ve kendi limitleriyle çalıştırır | §11.4, S-02, D-22 |
| **Action engine** | Öneri → doğrulama → onay → yürütme → geri okuma → denetim | §12 |
| **Repo sync** | GitHub repolarının sığ kopyasını günceller; arama ve okuma | §13 |
| **Panel** | React SPA; FastAPI'nin servis ettiği statik dosyalar | §14 |
| **Vault** | Kimlik bilgilerini zarf şifrelemeyle saklar | §15.3 |
| **CLI (`mia`)** | `init`, `backup`, `restore`, `rotate-key`, `reset-password`, `rebuild-warehouse`, `doctor`, `demo` | Container içinden `docker exec mia mia …` |

### 7.3 Süreç modeli

- **İki süreç, tek container (T-01, D-22).** DuckDB ayarları (`memory_limit`, `threads`, `enable_external_access`, `allowed_directories`, `lock_configuration`, `max_execution_time`) bir DuckDB örneği için **globaldir**; bağlantı başına ayrı limit ve sandbox mümkün değildir (2026-10-30'da doğrulandı). Bu yüzden:
  - **Yazıcı süreç** (API, scheduler, connector'lar, lake writer, warehouse builder) `mia.duckdb`'nin tek sahibidir.
  - Her başarılı warehouse çalışmasından sonra yazıcı, `core/hist/link/meta`nın tutarlı bir **yayın kuşağını** (`/data/published/gen-<n>.duckdb`, checkpoint + atomik kopya ya da yeni dosya) yayımlar ve `state.sqlite`'ta "güncel kuşak" işaretçisini atomik olarak değiştirir.
  - **Query worker süreci** (supervisor altında, aynı container) güncel kuşağı `READ_ONLY` açar; kendi `memory_limit`, `threads`, `max_execution_time` değerleri ve kilitli güvenlik ayarlarıyla çalışır. Ham Parquet'e erişim yalnızca `allowed_directories = lake kökü` ile mümkündür.
  - Eski kuşaklar, onları kullanan sorgu kalmayınca silinir (varsayılan son 2 kuşak tutulur).
  - Worker çökerse (OOM) yazıcı ve ingestion etkilenmez; supervisor yeniden başlatır.
- **Kaynak bütçesi:** Container limitleri (cgroup) içinde yazıcı ve worker'a ayrı `memory_limit`/`threads` verilir (varsayılan: worker için RAM'in %40'ı ve çekirdeklerin yarısı). Worker önünde eşzamanlı sorgu kabul sınırı (varsayılan 2) vardır (§17).
- **Asenkron G/Ç:** Connector'lar `httpx` (async) kullanır. CPU yoğun dönüşümler DuckDB içinde yapılır.
- **Ölçek kaçış kapısı:** DuckDB 2.0'ın "Quack" istemci/sunucu protokolü ve ClickHouse adaptörü ertelenmiş karardır (§23.2).

### 7.4 Ana veri akışları

1. **Çekim:** Scheduler → connector `fetch(stream, window)` → Arrow batch'leri + meta veri → lake writer → `meta.pulls` kaydı.
2. **Modelleme:** Yeni çekim → warehouse builder ilgili modelleri artımlı çalıştırır → `core` (V-02 değiştirme kuralı uygulanmış görünüm ve tablolar), `hist` (sürümler), `link`.
3. **Sorgu:** Ajan → MCP `sql_query` → sandbox → DuckDB → sonuç + köken.
4. **Canlı okuma:** Ajan → `live_entity_get` → connector → kaynak API → sonuç (ayrıca `hist`e işlenir).
5. **Yazma:** Ajan → `actions_propose` → action engine (canlı durum + guardrail) → panel onayı → yürütme → geri okuma → denetim → ilgili akışın hedefli yeniden çekimi.

### 7.5 Ağ, portlar ve erişim

- Container tek port açar: `8790` (panel, panel API ve `/mcp`).
- **Varsayılan bağlama:** `127.0.0.1:8790`. Yerel istemciler (Claude Code, Cursor, Codex, Gemini CLI) doğrudan bağlanır.
- **Uzak erişim** (claude.ai, ChatGPT, başka makine) kullanıcının seçimidir. Belgelenen yollar:
  - Caddy ile otomatik HTTPS (compose profili `public`)
  - Cloudflare Tunnel
  - Tailscale Funnel
- Uzak erişimde S-03, S-06 ve S-09 zorunludur.
- MCP SDK'sının host doğrulaması (`transport_security` izinli host listesi) panelden ayarlanan "public URL" ile otomatik doldurulur. Aksi halde SDK gerçek hostname'lerde 421 döndürür.

### 7.6 Dizin düzeni (veri volume'u)

```
/data
├── lake/                         # Ham katman (V-01): append-only Parquet
│   └── source=<connector>/stream=<stream>/account=<acct>/month=<YYYY-MM>/pull=<pulled_at>-<uuid>.parquet
│       # çekim başına tek dosya; source_date kolon olarak (gün başına klasör yok → küçük dosya patlaması yok)
├── mia.duckdb                    # core · hist · link · meta (+ WAL); isteğe bağlı şifreli (D-12)
├── state.sqlite                  # Ayarlar, şifreli sırlar, iş kuyruğu, öneriler, denetim kaydı
├── repos/<owner>/<repo>/         # Sığ git kopyaları
├── exports/                      # Kaynakların bucket dosyalarının yerel ara kopyası (geçici; temizlenir)
├── backups/                      # Yerel otomatik yedekler (saklama sayısı ayarlanabilir)
└── logs/                         # Döner loglar (sırlar redakte edilmiş)
/run/secrets/mia_master_key       # Ana anahtar: ayrı dosya, 0400 (S-01)
```

### 7.7 Teknik değişmezler

| # | Değişmez | Zorlama |
|---|---|---|
| T-01 | `mia.duckdb`'ye yalnızca yazıcı süreç yazar. Ajan sorguları yalnızca query worker'da, yayımlanmış salt okunur kuşak üzerinde çalışır. | Mimari test + `sandbox:test` + SP-01 (worker OOM'unda ingestion sürer) |
| T-02 | Her connector idempotenttir: aynı pencereyi iki kez çekmek `core` sonucunu değiştirmez (V-02 değiştirme kuralı), yalnızca `hist`e sürüm ekler. | `connector:contract` |
| T-03 | Her akış düzeltme penceresini, geçmiş derinliğini, imleç türünü ve hız sınırı politikasını **beyan eder**; scheduler bunlara uyar. | Connector şema doğrulaması |
| T-04 | Warehouse modelleri deterministiktir ve hamdan sıfırdan yeniden kurulabilir. | `warehouse:rebuild` |
| T-05 | Şema değişiklikleri sürümlüdür; migration'lar ileri yönlüdür ve önceki sürümün fikstür verisiyle test edilir. | `migrations:test` |
| T-06 | Bağımlılık sürümleri kilitlidir (`uv.lock`, `pnpm-lock.yaml`). DuckDB sürümü ADR'de onaylanmış kararlı sürümdür: başlangıçta **2.0.0** (2.0.1 2026-10-30'da yalnızca dev ön sürümü); yama sürümü çıkınca SP-01 testleri geçerse yükseltilir. MCP Python SDK 2.x. | `deps:check` (ADR'deki sürüm listesine karşı) |
| T-07 | Dış API çağrıları yalnızca connector katmanından yapılır; başka modül doğrudan HTTP istemcisi açmaz. | İçe aktarma kuralı (import-linter) |
| T-08 | Her dış API sürümü connector içinde tek bir sabitte tanımlıdır; sürüm geçişi tek PR'dır. | `connector:contract` |

---

## 8. Depolama ve veri modeli

### 8.1 Neden DuckDB + Parquet + SQLite (D-03)

| Gereksinim | Karşılığı |
|---|---|
| Analitik iş yükü: huni, kohort, kampanya × gün × ülke | DuckDB sütun tabanlı ve vektörel çalışır. Bu sorgularda satır tabanlı Postgres'ten 10-100 kat hızlıdır ve veriyi çok daha sıkıştırılmış saklar. |
| Kolay self-host | Ayrı sunucu yok; tek dosya ve tek klasör |
| Tarihli, düzenli ham arşiv | Hive bölümlü Parquet: kaynak/akış/hesap/tarih. Klasör yapısı kendi başına okunabilir. Başka araçlarla (Python, Spark, ClickHouse) da açılabilir. |
| Geçmiş sürümler | Her çekim ayrı dosya; `hist` görünümleri |
| Uygulama durumu (OLTP) | SQLite: küçük ve sık yazmalar, WAL |
| Büyük derin mod verisi | Parquet bölüm budama (partition pruning) + DuckDB'nin bellek dışı (out-of-core) çalışması |

**Reddedilenler:**

- **Postgres:** Ek servis gerektirir; analitik sorgularda yavaştır.
- **ClickHouse:** Ek servis, RAM ihtiyacı yüksek; tek kullanıcı ölçeğinde gereksiz.
- **NoSQL:** İlişkisel birleştirme ve analitik SQL ihtiyacına uymaz.
- **DuckLake:** Zaman yolculuğu güzel, ama dosyaların sahipliğini alıyor ve şifreli katalogla çalışmıyor. v1'de düz hive Parquet kullanılır; DuckLake ertelenmiş karardır.

### 8.2 Katmanlar

| Şema | İçerik | Ajan erişimi |
|---|---|---|
| `raw` | Lake dosyaları üzerinde görünümler (akış başına `raw.<source>__<stream>`), tüm çekimler, ham kolonlar | Okuma (hata ayıklama ve özel ihtiyaç için) |
| `core` | Normalize, değiştirme kuralı uygulanmış (V-02), ortak şema; **ajanın ana çalışma alanı** | Okuma |
| `hist` | Gerçeklerin bütün çekim sürümleri (`*_versions`) ve varlıkların SCD2 tarihçesi | Okuma |
| `link` | Kaynaklar arası eşleştirmeler ve atıf iddiaları | Okuma |
| `meta` | Katalog, kolon sözlüğü, çekim kayıtları, akış durumu, kaynak uyarıları, kapsama | Okuma |
| `state` (SQLite, ATTACH edilmez) | Sırlar, öneriler, ayarlar | **Yok** (S-02) |

### 8.3 Veri değişmezleri

| # | Değişmez | Zorlama |
|---|---|---|
| V-01 | Ham çekim dosyası bir kez yazılır, değiştirilmez. **İki istisna:** (1) kullanıcının saklama politikası, (2) kişisel veri silme talebi (`mia purge --user-key …`): ilgili Parquet dosyaları kimlik eşlemeleri izlenerek yeniden yazılır, türetilmiş tablolar, önbellekler, öneri kanıtları ve loglar temizlenir, yedeklerde "geri yüklemede bastır" listesi tutulur, yeniden çekimde aynı kayıt tekrar alınmaz. Her silme `meta.retention_log`'a silinen içeriği içermeyen bir kayıtla yazılır. Sıkıştırma (V-08) bu kuralı bozmaz: birleştirilen dosya manifestli yeni bir nesnedir. | Lake writer API'si + `erasure:test` |
| V-02 | Her gerçek satırı `source`, `stream`, `account_id`, `pulled_at`, `pull_id`, `source_revision` taşır. Her akış bir **değiştirme kuralı** beyan eder: `append` (olay günlüğü), `keyed_upsert` (anahtar başına en yeni kaynak revizyonu) ya da `replace_scope` (bir kapsam, ör. hesap × gün, her çekimde **bütünüyle** değişir). `replace_scope` akışlarında `core`, o kapsamı kapsayan **en yeni tamamlanmış çekimin** satırlarından oluşur; yeni çekimde kaybolan satır `core`'dan çıkar ve `hist`'te `retracted_at` ile kalır. Öncelik `pulled_at`'e değil kaynağın kendi revizyon sırasına (`processingDate`, GCS `generation`, rapor zamanı) göre belirlenir. Boş sonuç da açık bir "boş kapsam" kaydıdır. Yarım kalmış (sayfalaması kesilmiş) çekim hiçbir zaman yayımlanmaz. | Model şablonu + `catalog:check` + `replacement:test` (kaybolan satır, kesik sayfalama, sırasız indirme, `as_of`) |
| V-03 | Zaman: her olay zaman damgası UTC `TIMESTAMPTZ` olarak saklanır. Kaynağın raporladığı gün `source_date` (kaynağın saat dilimiyle) ve `source_tz` ayrıca saklanır. Hiçbir model günleri saat dilimleri arasında yeniden dağıtmaz. | Model şablonu + test |
| V-04 | Para: tutar `DECIMAL(38,9)` + `currency` (ISO 4217) olarak, kaynağın verdiği para biriminde saklanır. Kaynak USD karşılığını da veriyorsa ayrı kolonda (`*_usd`) ve `vendor_reported` olarak tutulur. MIA kur çevirisi yapmaz; `core.fx_rates` sunar. | `metrics:guard` + şema testi |
| V-05 | Kaynağın gizlilik ve eşikleme uyarıları (GA4 `subjectToThresholding`/`samplingMetadatas`, Apple'ın <5 kullanıcı eşiği, AppsFlyer satır sınırı uyarısı) satır veya çekim düzeyinde saklanır ve katalogda görünür. | `connector:contract` |
| V-06 | Kısa saklama süreli kaynaklar (MAX 45 gün, AppsFlyer ham 31-60 gün, ASC Analytics ~35 gün, BigQuery sandbox 60 gün, Google Ads `change_event` 30 gün, Apple Ads değişiklik geçmişi 6 ay, Meta `activities`) en az günlük çekilir. Kaçırılan gün, pencere kapanmadan otomatik yeniden denenir; kapanırsa kalıcı boşluk olarak `meta.gaps`'e yazılır. | Scheduler testi + `meta.gaps` |
| V-07 | Kimlik eşleştirme (link) yalnızca kaynakların kendi bildirdiği anahtarlardan yapılır. Olasılıksal (fingerprint) eşleştirme yapılmaz. | İnceleme + test |
| V-08 | Lake dosya sayısı sınırlıdır: çekim başına tek dosya, ay bölümü, varsayılan açık sıkıştırma, değişmemiş çekimde dosya yok. | `perf:bench` (dosya sayısı ve açılış süresi) |

### 8.4 Ortak kolonlar (her gerçek tablosunda)

| Kolon | Tip | Anlamı |
|---|---|---|
| `project_id` | VARCHAR | Projenin kimliği (`core.projects`). **Yalnızca `core`/`hist`/`link`te**, modelleme sırasında atamalardan türetilir; ham katmanda yoktur. Atanmamışsa NULL; NULL satırlar yalnızca portföy kapsamında ve "unassigned" olarak görünür. |
| `app_id` | VARCHAR | MIA'nın iç uygulama kimliği (`core.apps`); eşleşmemişse NULL |
| `source` | VARCHAR | Connector kimliği (`meta_ads`, `revenuecat`…) |
| `stream` | VARCHAR | Akış adı |
| `account_id` | VARCHAR | Kaynaktaki hesap, proje veya mülk kimliği |
| `source_date` | DATE | Kaynağın raporladığı gün (kaynağın saat diliminde) |
| `source_tz` | VARCHAR | IANA saat dilimi |
| `pulled_at` | TIMESTAMPTZ | Çekim zamanı |
| `pull_id` | UUID | `meta.pulls` referansı |
| `vendor_computed` | BOOLEAN | Değer kaynağın kendi hesaplaması mı (D-10) |

### 8.5 `core` tabloları

Taneciklik (grain) ve doğal anahtar her tablo için katalogda tanımlıdır. Aşağıdaki liste v1'in tam listesidir.

**Varlıklar ve eşleme**

| Tablo | Taneciklik | Önemli kolonlar |
|---|---|---|
| `core.projects` | Proje | `project_id`, `name`, `aliases` (liste), `description`, `reporting_currency_hint`, `created_at` |
| `core.connections` | Bağlantı (sırsız görünüm) | `connection_id`, `source`, `level` (account/project), `owner_project_id` (proje düzeyiyse), `display_name`, `status`, `expires_at` |
| `core.project_bindings` | Proje × bağlantı × parça | `project_id`, `connection_id`, `source`, `selector_type` (store_app / ad_account / campaign / rc_project / ga4_property / bq_dataset / ad_unit / mmp_app / repo), `selector_value`, `method` (auto/manual) |
| `core.apps` | Uygulama | `app_id`, `project_id`, `name`, `platform` (ios/android), `bundle_id`/`package_name`, `apple_adam_id`, `play_package`, `revenuecat_app_id`, `adapty_app_id`, `superwall_app_id`, `ga4_property_id`, `ga4_stream_id`, `bq_dataset`, `admob_app_id`, `max_package`, `appsflyer_app_id`, `adjust_app_token`, `tenjin_app_id`, `reporting_tz` (bilgi amaçlı) |
| `core.project_repos` | Proje × repo | `project_id`, `repo`, `default_branch`, `paths` (monorepo alt yolu), `role` (app/backend/shared) |
| `core.ad_accounts` | Reklam hesabı | `platform`, `account_id`, `name`, `currency`, `timezone`, `status` |
| `core.ad_campaigns` | Kampanya (güncel durum) | `platform`, `campaign_id`, `name`, `status`, `objective`, `bid_strategy`, `target_roas`, `target_cpa`, `daily_budget`, `budget_level` (campaign/adset), `countries`, `promoted_app_ref`, `app_id`, `smart_promotion_type`, `advantage_state` (Meta), `cpa_goal`, `search_match` (Apple Ads), `config` (JSON) |
| `core.ad_sets` | Reklam seti / ad group | `platform`, `adset_id`, `campaign_id`, `status`, `effective_status`, `daily_budget`, `bid_amount`, `bid_strategy`, `countries`, `optimization_goal`, `optimization_event`, `attribution_setting`, `learning_stage`, `config` (JSON; platformun tam yapılandırması) |
| `core.ads` | Reklam / kreatif | `platform`, `ad_id`, `adset_id`, `status`, `creative_ref`, `format` |
| `core.creatives` | Kreatif / asset | `platform`, `creative_id`, `name`, `type` (video/image/text/playable), metin alanları (başlık, gövde, CTA), medya hash ve URL'leri, süre, küçük resim, dil; serbest metin S-08 kapsamında güvenilmeyen veri |
| `core.ad_creative_map` | reklam × kreatif/asset (sürümlü) | Hangi reklam hangi kreatif ve asset'leri kullanıyor; Google App kampanyalarında ad group × asset ilişkisi |
| `core.google_asset_perf_daily` | ad group × asset × gün | `ad_group_ad_asset_view` metrikleri ve `performance_label` (`vendor_reported`); asset sonuçlarının bağımsız toplanamayacağı katalogda yazılı |
| `core.conversion_actions` | dönüşüm eylemi (sürümlü) | Google `ConversionAction` ayarları (sayma, geriye bakma penceresi, atıf modeli, değer kuralı, birincil/ikincil), App kampanyasının `selective_optimization` listesi; Meta set `promoted_object.custom_event_type` ve `attribution_spec` |
| `core.asa_keywords` | Apple Ads keyword | `keyword_id`, `adgroup_id`, `text`, `match_type`, `status`, `bid` |
| `core.asa_negative_keywords` | Negatif keyword | Kampanya veya ad group düzeyi |
| `core.products` | Abonelik ve ürün | `provider`, `store`, `product_id`, `period`, `type`, `price` + `currency` (store kataloğundan; varsa) |

**Reklam performansı (kaynakların bildirdiği değerler)**

| Tablo | Taneciklik | Önemli kolonlar |
|---|---|---|
| `core.ad_perf_{campaign,adset,ad,keyword}_daily` | Seviye başına **ayrı tablo**: platform × varlık × `source_date` (ülke kırılımı ayrı tablolarda: `core.ad_perf_*_country_daily`). Böylece seviyeler ve ülke/ülkesiz satırlar aynı tabloda karışmaz; toplama çift sayım yapmaz. | `entity_id`, `spend`, `currency`, `impressions`, `clicks`, `installs_reported`, `taps` (ASA); tekil sayımlar (reach, frequency) `not_additive` işaretli |
| `core.ad_conversions_daily` | platform × seviye × varlık × gün × ülke × `action_type` × `attribution_window` × `measurement_product` (ör. Google modellenmiş / ICM / SKAN; birbiriyle **toplanmaz**) | `value_count`, `value_amount`, `currency`, `conversion_date_basis` (click/conversion) |
| `core.ad_apple_attribution_daily` | kaynak (ağ/MMP) × kampanya × gün × postback | `framework` (`skan` / `aak`), `version`, `postback_sequence`, `coarse_value`, `fine_value`, `source_identifier` (hiyerarşik), `winning`, `conversion_type` (indirme / yeniden etkileşim), `date_basis`; desteklenmeyen alanlar NULL ve katalogda açık |
| `hist.conversion_value_schemas` | uygulama × şema sürümü × geçerlilik aralığı | SKAN/AAK dönüşüm değeri şeması (GA4 Admin API, MMP veya kullanıcının girdiği); `24` gibi bir değerin o tarihte ne anlama geldiği |
| `core.asa_search_terms_daily` | ad group × arama terimi × gün × ülke | `impressions`, `taps`, `installs_reported`, `spend` |
| `core.asa_impression_share` | uygulama × arama terimi × hafta/gün × ülke | `share_low`, `share_high`, `rank`, `search_popularity` (Apple'ın verdiği haliyle) |
| `core.asa_search_term_popularity` | arama terimi × ülke × tür (genre) × dönem | Apple Ads Platform API arama terimi popülerliği: sıralama ve popülerlik (1-5 ve 1-100 ölçekleri ayrı kolonlarda); mevcut kampanyaların **dışındaki** keyword adaylarını görmek için; `vendor_computed` |
| `core.ad_change_events` | platform × olay | Platformların kendi değişiklik geçmişi: Google Ads `change_event` (son 30 gün), Apple Ads audit/change history (6 ay), Meta hesap `activities`. Kolonlar: `effective_at`, `actor_type` (ui/api/automation), `actor`, `entity`, `field`, `old_value`, `new_value`, `client_type` |

**Store**

| Tablo | Taneciklik | Kaynak |
|---|---|---|
| `core.store_engagement_daily` | uygulama × gün × ülke × kaynak türü (`source_type`) | ASC Analytics (impressions, page views, taps), Play `store_performance` (visitors, acquisitions) |
| `core.store_installs_daily` | uygulama × gün × ülke × boyut (cihaz, sürüm, kaynak; store hangisini veriyorsa) | ASC Analytics Downloads, Play `installs` |
| `core.store_sales` | satış satırı (ASC Sales & Trends / Play sales/earnings) | Birim, `proceeds`, `currency`, ülke, SKU |
| `core.store_reviews` | yorum | Puan, metin, ülke, sürüm, tarih, yanıt |
| `core.store_vitals_daily` | uygulama × gün × metrik | Play Vitals, ASC Crashes (opt-in) |

**Gelir ve abonelik (sağlayıcıdan bağımsız birleşik şema + sağlayıcıya özel tablolar)**

| Tablo | Taneciklik | Not |
|---|---|---|
| `core.transactions` | mağaza işlemi × gözlem revizyonu | İşlemin **değişebilir** gözlemi (ör. RevenueCat export satırı iade sonrası güncellenir): `provider`, `store_transaction_id`, `original_store_transaction_id`, `purchased_at`, `refunded_at`, `price` ve `purchase_price` (iade sonrası ayrımıyla), vergi/komisyon yüzdeleri, `is_trial_period`, `is_trial_conversion`, `renewal_number`, `presented_offering`, `offer`, `rc_original_app_user_id`, `rc_last_seen_app_user_id_alias`; `keyed_upsert` |
| `link.transaction_xref` | aynı mağaza işleminin farklı kaynaklardaki kayıtları | RevenueCat, Superwall, Adapty ve store raporundaki kopyaları `store_transaction_id` ile bağlar; çözülemeyenler açıkça işaretli. Ajan hangi temeli kullanacağını seçer; çift sayım önlenir |
| `core.revenue_events` | yaşam döngüsü olayı (değişmez) | `provider` (revenuecat/adapty/superwall/store), `user_key`, `event_type` (ortak enum: `trial_start`, `trial_convert`, `initial_purchase`, `renewal`, `cancellation`, `uncancellation`, `expiration`, `billing_issue`, `refund`, `product_change`, `non_renewing_purchase`), `raw_event_type`, `product_id`, `store`, `environment`, `price` + `currency`, `proceeds`, `tax`, `commission` (sağlayıcının verdiği haliyle), `*_usd` (`vendor_reported`), `country`, `renewal_number`, `period_type`, `occurred_at`, `transaction_id`, `original_transaction_id`, `amount_semantics` (ör. iade olayında negatif tutar mı, işlem gözleminde net mi). İşlem gözlemleriyle **toplanmaz** (katalogda `overlaps_with:core.transactions`) |
| `core.subscriptions` | abonelik (güncel durum) | Durum, dönem tarihleri, otomatik yenileme |
| `core.customers` | sağlayıcı müşterisi | `first_seen_at`, `last_seen_at`, ülke, platform, uygulama sürümü |
| `core.customer_attributes` | müşteri × anahtar | `key`, `value`, `updated_at`. RevenueCat `$mediaSource`, `$campaign`, `$adGroup`, `$keyword`, `$appleAds*`, `$firebaseAppInstanceId`… |
| `core.paywall_events` | olay | Superwall/Adapty paywall görüntüleme, kapanma, dönüşüm olayları; placement, paywall, deney |
| `core.experiments` | deney × varyant | RevenueCat/Superwall/Adapty deney tanımları (sağlayıcı veriyorsa) |
| `core.experiment_enrollments` | kullanıcı × deney × varyant | Katılım ve gösterim (exposure) kayıtları ayrı; RevenueCat `enrolled_experiments_by_layer`, Superwall ve Adapty olayları |
| `core.vendor_charts` | sağlayıcı grafiği × gün × segment | RevenueCat Charts, Adapty analytics export; **her zaman `vendor_computed = true`** |

**Analitik (Firebase / GA4)**

| Tablo | Taneciklik | Not |
|---|---|---|
| `core.ga4_report_rows` | rapor tanımı × satır | `report_def_id`, `dimensions` (STRUCT/MAP), `metrics`, `thresholded`, `sampled`, `other_row_loss`; tanımlar `meta.ga4_report_defs` |
| `core.firebase_events` | olay (derin mod) | `event_ts`, `event_name`, `user_pseudo_id`, `user_id`, `platform`, `app_version`, `country`, `traffic_source_*`, `params` (MAP), `user_props` (MAP); `app_id/date` bölümlü |

**Reklam geliri**

| Tablo | Taneciklik | Kaynak |
|---|---|---|
| `core.ad_revenue_daily` | uygulama × gün × ülke × format × ağ × ad unit | AdMob (network/mediation), MAX Revenue Reporting |
| `core.user_ad_revenue` | kullanıcı × gün × ad unit | MAX User-Level (IDFA/GAID, IDFV, `user_id`, gösterim, gelir) |

**MMP**

| Tablo | Taneciklik | Kaynak |
|---|---|---|
| `core.mmp_aggregate_daily` | MMP × uygulama × gün × medya kaynağı × kampanya × ülke | AppsFlyer aggregate, Adjust Report Service, Tenjin |
| `core.mmp_installs` | atfedilmiş kurulum (ham) | AppsFlyer raw, Adjust bucket |
| `core.mmp_events` | uygulama içi olay (ham) | Aynı |

**Diğer**

| Tablo | Not |
|---|---|
| `core.fx_rates` | ECB günlük referans kurları (`date`, `base`, `quote`, `rate`). Kimlik bilgisi gerektirmeyen kaynak (C-17). |

### 8.6 `hist` katmanı

- **`hist.<fact>_versions`:** Her `core` gerçek tablosunun bütün çekim sürümleri (değiştirme kuralı uygulanmamış); `retracted_at` yeni çekimde kaybolan satırları işaretler.
- **`hist.ad_entity_changes`:** Kampanya, set, reklam ve keyword alanlarının SCD2 tarihçesi: `entity`, `field`, `old_value`, `new_value`, `effective_at` (platformun değişiklik zamanı; biliniyorsa), `observed_at` (MIA'nın farkı gördüğü zaman), `actor`, `evidence` (`change_event` | `snapshot_diff` | `mia_action:<id>`). Kaynak, `core.ad_change_events` (platformun kendi geçmişi) ile anlık görüntü farklarının birleşimidir. Yalnızca anlık görüntüyle görülen değişiklik bir **aralıktır** (önceki ve sonraki gözlem arası) ve aktörü bilinmez; ajan bunu kesin zaman gibi sunmamalıdır.
- **Yapılandırma tarihçesi (SCD2):** `hist.product_prices` (store × ürün × ülke × fiyat noktası × geçerlilik; ASC fiyat planları ve Play temel plan bölgesel fiyatları), `hist.offerings` (RevenueCat offering, paket ve hedefleme), `hist.paywall_config` (Superwall/Adapty paywall ve placement yapılandırması), `hist.app_builds` (uygulama sürümü × build × yayın tarihi × repo commit'i; store ve repo etiketlerinden).
- **Zaman yolculuğu:** `sql_query(as_of => TIMESTAMP)` çağrısı, `core` görünümlerini `pulled_at <= as_of` olan en son sürümle değiştirir. Uygulama: DuckDB tablo makroları (`core_as_of.<table>(ts)`) ve sandbox içinde şema yeniden yönlendirmesi (SP-07 kapsamında).

### 8.7 `link` katmanı

| Tablo | İçerik | Nasıl oluşur (V-07) |
|---|---|---|
| `link.campaign_app` | platform × kampanya → `app_id` → `project_id` | Otomatik: Google Ads `app_campaign_setting.app_id`, Meta `promoted_object.application_id`/store URL, Apple Ads `promotedObjectId` (yalnızca `APPSTORE_APP`), TikTok `app_id`. Elle düzeltme panelde. `method` = auto/manual. |
| `link.store_app` | store kimlikleri → `app_id` | Keşif + elle onay |
| `link.user_alias` | sağlayıcı müşterisi × alias | RevenueCat alias'ları ve aktarımları (`first_seen`, `last_seen`, `merged_into`, aktarım kanıtı) |
| `link.acquisition_episodes` | kullanıcı × edinme bölümü | Kurulum / yeniden kurulum / yeniden etkileşim: `touch_at`, `install_at`, `conversion_type`, yeniden etkileşim penceresi, sağlayıcının birincil atıf bayrağı (ör. AppsFlyer `is_primary_attribution`). Atıf iddiaları bölüme bağlanır; böylece bir kullanıcının bütün geliri bütün iddialarla çarpılmaz |
| `link.user_identity` | `app_id` × sağlayıcı ad alanı × kimlik türü A × değer A ↔ B (gözlenme ve geçerlilik zamanıyla) | Kaynakların kendi bildirdiği eşlemeler. Örnekler: RevenueCat `$firebaseAppInstanceId`, `$idfv`, `$gpsAdId`, `$appsflyerId`, `$adjustId` öznitelikleri; MAX `user_id`/IDFV; Adapty `customer_user_id`; GA4 `user_id` |
| `link.attribution_claims` | kullanıcı × edinme bölümü × atıf iddiası | **Bir kullanıcı için birden çok iddia olabilir.** Her iddia: `claim_source` (revenuecat_attr / asa_adservices / meta_install_referrer / ga4_first_user / appsflyer / adjust / tenjin), `platform`, `campaign_id`, `adset_id`, `ad_id`, `keyword_id`, `claimed_at`, `claim_type` (click/view), ham kanıt referansı. MIA hakemlik yapmaz. |

### 8.8 `meta` katmanı

| Tablo | İçerik |
|---|---|
| `meta.datasets` | Tablo ve görünümler: açıklama, taneciklik, anahtarlar, kaynaklar, katman |
| `meta.columns` | Kolon sözlüğü: tip, açıklama, birim, örnek, `vendor_computed`, eşdeğer kaynak alan adı, **`additivity`** (`sum_safe` / `not_additive` / `overlaps_with:<kolon>`; belge özelliği, hesap değil), **`pii_class`** (`none` / `pseudonymous_id` / `ad_id` / `direct`), **`mcp_exposure`** (`show` / `hash` / `hide`; S-10) |
| `meta.sources` | Bağlı kaynaklar, hesaplar, durum (token sonu dahil) |
| `meta.streams` | Akış: imleç, son başarı, düzeltme penceresi, geçmiş derinliği, geçmiş çekim ilerlemesi, takvim |
| `meta.pulls` | Her çekim: pencere, satır sayısı, süre, hata, uyarılar, API sürümü |
| `meta.gaps` | Kalıcı veya geçici boşluklar (kaynak, akış, tarih, neden) |
| `meta.caveats` | Kaynak bazında bilinen sınırlar (insan dilinde, İngilizce): eşikleme, gecikme, düzeltme |
| `meta.coverage` | Kaynak × uygulama × tarih aralığı: hangi gün için hangi veri var (salt sayım; iş metriği değil) |
| `meta.capabilities` | Kaynak × platform × soru türü: `user_level_join`, `aggregate_only`, `campaign_cohort_ad_revenue`, `ios_user_level_attribution`… → `available` / `restricted` / `observed` / `vendor_modeled` / `unavailable`, etkin tarih, kanıt bağlantısı. Kullanıcının bağlantılarından ve plan algılamasından otomatik doldurulur. |
| `meta.ga4_report_defs` | Standart moddaki GA4 rapor tanımları (varsayılan set + ajanın isteğe bağlı oluşturdukları) |

### 8.9 Saklama ve boyut

- **Varsayılan:** Ham ve normalize katmanlar süresiz saklanır.
- **Derin mod Firebase olayları:** Varsayılan 25 ay, panelden ayarlanabilir. Silme V-01'e göre kayıtlıdır.
- **Sıkıştırma (V-08, varsayılan açık):** Pencereleri kapanmış aylar için çekim dosyaları arka planda ay başına tek dosyada birleştirilir (yeni nesne + manifest kaydı; içerik ve sürüm bilgisi korunur). İçeriği önceki çekimle aynı olan çekim için yeni dosya yazılmaz; `meta.pulls`'a "değişmedi" (içerik hash'i) kaydedilir. `hist.*_versions` için ara sürümleri "ilk ve son"a indirgeme isteğe bağlıdır (`mia compact --versions`).
- **Boyut tahmini** (SP-12 ile doğrulanacak):
  - Reklam, gelir ve store verisi: uygulama başına yılda yüzlerce MB.
  - Derin mod: ZSTD Parquet'te olay başına ~60-150 bayt. Günde 1M olay (standart GA4 mülkünün günlük export sınırı) ≈ ayda ~2-4 GB; daha büyük hacim yalnızca sınırı olmayan (GA4 360) mülklerde.

### 8.10 Katalog ve veri sözlüğü

- Her `core`, `hist`, `link` ve `meta` tablosu `warehouse/catalog/<table>.yaml` dosyasıyla belgelenir: açıklama, taneciklik, anahtar, kolonlar (açıklama + birim + kaynak alan), örnek birleştirmeler, bilinen tuzaklar.
- `catalog:check` kapısı: belgelenmemiş kolon olamaz.
- Katalog MCP'de `catalog_list` ve `catalog_describe` ile, panelde veri gezgininde sunulur.
- **Örnek birleştirmeler** ("join recipes") iş metriği formülü içermez. Yalnızca hangi anahtarla hangi tabloların bağlanacağını gösterir. Örnek: "`core.revenue_events` ↔ `link.attribution_claims` ↔ `core.ad_campaigns`, `user_key` ve `campaign_id` üzerinden".

---

## 9. Connector çerçevesi

### 9.1 Sözleşme

Her connector `mia/connectors/<id>/` altında yaşar ve şunları beyan eder (Python sınıfı + `connector.yaml`):

| Alan | İçerik |
|---|---|
| `id`, `display_name`, `category` | Ör. `meta_ads`, "Meta Ads", `ads` |
| `api_version` | Tek sabit (T-08) |
| `auth` | Tür (`oauth2_user` / `service_account` / `api_key` / `jwt_es256` / `none`) + kimlik bilgisi JSON şeması (panel formu bundan üretilir) + resmî kurulum rehberi bağlantıları |
| `egress_domains` | İzinli alan adları (U-05) |
| `discover()` | Hesapları, uygulamaları, mülkleri ve kampanyaları bulur |
| `test_connection()` | Asgari çağrıyla kimlik bilgisini ve izinleri doğrular; eksik izni adıyla bildirir |
| `streams[]` | Akış listesi (aşağıda) |
| `live_get(entity)` | Canlı varlık okuma (yalnızca reklam ağları) |
| `writes[]` | Desteklenen yazma işlemleri; her biri `validate()`, `build_payload()`, `apply()`, `read_back()`, `inverse()` (§12) |
| `rate_limit` | Kova (bucket) politikası: istek/saniye, istek/saat, kota başlıkları, geri çekilme |

**Akış beyanı:**

| Alan | Anlamı |
|---|---|
| `name` | Ör. `insights_daily_country` |
| `cursor` | `date_window` / `updated_since` / `file_listing` / `report_instance` / `full_snapshot` |
| `max_window` | Tek istekte en fazla kaç gün (TikTok 30, Apple Ads günlük 90, MAX 45…) |
| `backfill_depth` | Kaynağın izin verdiği en eski tarih (Meta 37 ay, ASC Sales günlük 365 gün…) |
| `restatement_days` | Her çekimde geriye doğru yeniden okunan gün sayısı (yayın gecikmesi ve kaynağın düzeltme politikası) |
| `replacement` | `append` / `keyed_upsert` / `replace_scope` + kapsam tanımı (ör. `account × source_date`) ve `source_revision` alanı (V-02) |
| `attribution_lookback` | Kaynaktaki atıf/dönüşüm penceresi (ör. Google'da dönüşüm eylemi başına 90 güne kadar). Düzeltme penceresi bundan **ayrıdır**: yayın gecikmesi ≠ atıf olgunluğu. Pencere, mümkünse kullanıcının gerçek ayarlarından (ör. `ConversionAction.click_through_lookback_window_days`) türetilir. |
| `deep_reconcile` | Düzeltme penceresinin dışındaki eski dönemler için seyrek derin yeniden çekim (varsayılan: ayda bir, son 90 gün); farklar `hist`e yeni revizyon olarak girer |
| `schedule` | Varsayılan sıklık (ör. 6 saatte bir) ve kaynağın veri yayın saati (ör. ASC günlük raporlar ~08:00 PT) |
| `retention_window` | Kaynakta verinin kaybolduğu süre (V-06) |
| `schema` | Arrow şeması + ham alan eşlemesi |
| `caveats` | `meta.caveats` metni |

### 9.2 Çekim döngüsü

1. Scheduler, akışın `next_due` zamanı gelince işi kuyruğa alır.
2. Pencere hesaplanır: `[son_başarılı_bitiş − restatement_days, bugün]`, `max_window` parçalarına bölünür.
3. Her parça için `fetch` çağrılır. Arrow batch'leri lake writer'a akar (bellekte tüm veri tutulmaz).
4. Başarılı parça `meta.pulls`a yazılır, imleç ilerler.
5. Akışın bütün parçaları bitince warehouse builder ilgili modelleri artımlı çalıştırır.
6. Geçmiş veri çekimi (backfill), en yeni günden geriye doğru ve düşük öncelikle ilerler. Böylece yeni kullanıcı ilk saatte güncel veriyi görür.
7. **Boşluk taraması:** Günlük olarak `meta.coverage` beklenen günlerle karşılaştırılır; eksik günler yeniden kuyruğa alınır (V-06).

### 9.3 Hata ve yeniden deneme

| Durum | Davranış |
|---|---|
| Hız sınırı (429, `RESOURCE_EXHAUSTED`, Meta BUC, TikTok 40100) | Kaynağın başlığına (`Retry-After`, `RateLimit-Reset`, `X-FB-Ads-Insights-Throttle`) göre bekle; kova politikasını uyarla |
| Geçici hata (5xx, zaman aşımı) | Üstel geri çekilme + jitter, en fazla 5 deneme |
| Kimlik hatası (401/403, iptal edilmiş token) | Akışı durdur; kaynak durumunu `auth_error` yap; panel ve `mia_overview` bildirir (J-09) |
| İzin eksik | `test_connection` mesajı + eksik iznin adı |
| Şema değişikliği (beklenmeyen kolon) | Ham veri yine yazılır (tip esnek); normalize model bilinmeyen kolonu yok sayar; `meta.pulls.warnings` |
| Rapor henüz hazır değil (ASC 404, MAX 08:00 UTC öncesi) | "Henüz yayınlanmadı" durumu; bir sonraki yayın saatinde tekrar |

### 9.4 Kimlik doğrulama türleri

| Tür | Kaynaklar | Panel akışı |
|---|---|---|
| OAuth2 (kullanıcının kendi Google Cloud OAuth istemcisi) | Google Ads, AdMob, (isteğe bağlı) GA4/BigQuery | Kullanıcı kendi OAuth istemcisini oluşturur (rehber). MIA loopback/PKCE ile yönlendirme yapar ve refresh token'ı saklar. Uzak kurulumda yönlendirme adresi "public URL" üzerinden kurulur. |
| Service account JSON | GA4, BigQuery, Google Play (GCS + Reporting API + Publisher API) | Dosya yükle; MIA gereken rolleri listeler ve test eder |
| ES256 JWT | App Store Connect (API key), Apple Ads (client secret JWT) | `.p8` yükle veya yapıştır + kimlikler; MIA token'ı her çalıştırmada yeniden üretir |
| Uzun ömürlü token | Meta (system user), TikTok (advertiser OAuth → kalıcı token), RevenueCat v2 secret, Adapty, Superwall, MAX report key, AppsFlyer v2, Adjust, Tenjin, GitHub fine-grained PAT | Yapıştır + test |
| Bulut bucket kimliği | RevenueCat Scheduled Export, Adapty S3/GCS, Adjust raw | Kullanıcının kendi bucket'ı (S3/GCS/Azure) için salt okunur kimlik |
| Yok | ECB FX | — |

**Bağlantı düzeyi (§3.4):** Her connector `connection_level` beyan eder (`account` ya da `project`). Hesap düzeyi bağlantı bir kez kurulur ve birçok projeye atanabilir; çekim bağlantı başına bir kez yapılır, satırlar atamalara göre `project_id` alır. Proje düzeyi bağlantı yalnızca sahibi olan projeye yazar.

**Yazma kimlikleri ayrıdır (D-13).** Okuma ve yazma için farklı token veya kapsam tutulabilir. Yazma kapsamı yalnızca kullanıcı "yazmayı etkinleştir" adımını tamamlayınca istenir. Örnekler: Meta `ads_management`, Apple Ads "API Read & Write" rolü, Google Ads OAuth (aynı kapsam; yazma işlem bazında kapatılabilir).

### 9.5 Test altyapısı

- **Kayıtlı yanıtlar (fixtures):** Her akış için gerçek API'den alınmış, sırları ve kişisel verisi temizlenmiş yanıt kayıtları (`tests/fixtures/<connector>/…`). Kayıt aracı (`mia dev record`) redaksiyonu zorunlu uygular.
- **Kontrat testleri** (`connector:contract`): Şema eşlemesi, sayfalama, pencere bölme, idempotentlik (T-02), hata eşlemesi, `egress_domains` dışı çağrının reddi.
- **Altın dosya testleri:** Fikstürden üretilen `core` satırları beklenen dosyayla karşılaştırılır.
- **Demo üreticisi:** `mia demo` aynı ham formatta sentetik veri üretir: 3 proje, 4 reklam ağı, 12 ay, tutarlı kimlikler ve atıf iddiaları, bilinçli eşleşme boşlukları. Ayrıca **bilinen doğrular** dosyası üretir (gerçek harcama, kurulum, kohort geliri). Tuzaklar bilinçli olarak eklenir: geç iadeler, kayıp kimlikler, gizlilik bastırması, yeniden kurulumlar, karışık saat dilimleri ve para birimleri, düzeltmede kaybolan satırlar, birbiriyle çakışan ölçüm ürünleri. Hem J-01'in hem MCP/panel E2E testlerinin hem de ajan değerlendirme paketinin (§19.2) girdisidir. Bilinen doğruları **MIA hesaplamaz**; üretici onları sentetik verinin tohumu olarak yazar.
- **Canlı duman testi** (isteğe bağlı, elle): `mia dev live-check <connector>` geliştiricinin kendi kimlik bilgisiyle tek pencere çeker. CI'da çalışmaz.

---

## 10. Kaynak kataloğu

Bu bölümdeki bilgiler 2026-10-30'da resmî dokümanlardan doğrulandı (kaynakça §29). "(SP-xx)" işareti doğrulanamayan ve spike'la kapatılacak noktayı gösterir. Her connector'ın `connector.yaml` dosyası bu bölümden üretilir; değişiklik ADR gerektirir.

### 10.1 Özet tablo

| # | Kaynak | Kategori | Kimlik | Ana akışlar | Geçmiş | Düzeltme | Yazma | Faz |
|---|---|---|---|---|---|---|---|---|
| C-01 | RevenueCat | Gelir | v2 secret key (+ bucket) | Export dosyaları / müşteriler, abonelikler, işlemler, öznitelikler; Charts (vendor) | Export'un içerdiği kadar; REST: tamamı | Export `updated_at`; REST 7 gün | — | P4 |
| C-02 | Adapty | Gelir | API key + bucket | S3/GCS günlük olaylar; analytics export (vendor) | Elle tarih aralığı export'u | 3 gün | — | P6 |
| C-03 | Superwall | Paywall + gelir | Org API key (`data:read`) | Query API (ClickHouse SQL): olaylar, işlemler, abonelik durumu | Sağlayıcının sakladığı kadar (SP-14) | 48 saat | — | P6 |
| C-04 | App Store Connect | Store | ES256 API key | Sales & Trends, Analytics Reports, Finance, yorumlar | Günlük satış 365 gün; Analytics ~35 gün (SP-06) | Analytics: en yeni `processingDate` geçerli | — | P4 |
| C-05 | Google Play | Store | Service account | GCS rapor bucket'ı, Reporting API (vitals), voided purchases, yorumlar | Bucket'taki her şey | Ay dosyası tamamen değişir | — | P4 |
| C-06 | Firebase / GA4 (standart mod) | Analitik | Service account / OAuth | runReport (rapor tanımları), runFunnelReport (alpha), kohort | Toplu raporlar 14 aydan eski de olabilir; huniler saklama süresiyle sınırlı | 14 gün | — | P5 |
| C-07 | Firebase / BigQuery köprüsü (derin mod) | Analitik | Service account | `events_YYYYMMDD` → Parquet | BigQuery'de ne varsa | D-1…D-3 | — | P5 |
| C-08 | Google Ads | Reklam | OAuth (kullanıcının Cloud projesi) | GAQL: kampanya, ad group, asset, ülke, dönüşüm eylemi, SKAN | Günlük 37 ay | 30 gün | ✓ | P4 |
| C-09 | Meta Ads | Reklam | System user token | Insights (async): hesap, kampanya, set, reklam × ülke × eylem; varlıklar | 37 ay | 28 gün | ✓ | P4 |
| C-10 | Apple Ads | Reklam | OAuth client credentials (ES256 JWT) | Kampanya, ad group, reklam, keyword ve arama terimi raporları; gösterim payı | Günlük parçalar 90 gün/istek; saatlik 365 gün | 7 gün | ✓ | P4 |
| C-11 | TikTok Ads | Reklam | Advertiser OAuth → kalıcı token | Integrated report (kampanya, set, reklam × ülke) | SP-11 | 2 gün | ✓ | P6 |
| C-12 | AdMob | Reklam geliri | OAuth | Network ve mediation raporları | SP-13 | 30 gün | — | P5 |
| C-13 | AppLovin MAX | Reklam geliri | Report key | Revenue Reporting, User-Level Ad Revenue | **45 gün** (V-06) | 7 gün | — | P5 |
| C-14 | AppsFlyer | MMP | v2 bearer token | Aggregate (geo-by-date, partners-by-date), raw installs ve olaylar (plan izin veriyorsa) | Aggregate 25 ay; raw 31-60/90 gün | 14 gün | — | P6 |
| C-15 | Adjust | MMP | API token (+ bucket) | Report Service (Parquet); ham veri kullanıcı bucket'ından | SP-15 | 14 gün | — | P6 |
| C-16 | Tenjin | MMP | API token | Reporting Metrics API tabloları | SP-15 | 7 gün (kohort 37) | — | P6 |
| C-17 | ECB FX | Referans | — | Günlük referans kurları | 1999'dan beri | — | — | P4 |

### 10.2 Ortak notlar

- **Kaynak takvimi:** Her akış kaynağın veri yayın saatine göre planlanır. Gereksiz çağrı yapılmaz; kota korunur.
- **İlk bağlantıda öncelik:** Kısa saklamalı akışlar ve "bugünden itibaren biriken" akışlar (ASC Analytics ONGOING isteği, MAX user-level) bağlantı anında başlatılır. Bu durum panelde açıkça yazar.
- **Uygulama keşfi:** Her connector'ın `discover()` sonucu `link.store_app` ve `link.campaign_app` için aday üretir. Kullanıcı panelde onaylar (J-03).

### 10.3 C-01 RevenueCat

- **Kimlik:** REST API v2 secret key, proje kapsamlı. Gerekli izinler (okuma): `customer_information:customers:read`, `…:subscriptions:read`, `…:purchases:read`, `project_configuration:*:read`; isteğe bağlı `charts_metrics:charts:read`.
- **Hız sınırları:** Customer Information 480/dk, Charts & Metrics 25/dk, Project Configuration 60/dk.
- **Gerçek (2026-10-30'da doğrulandı):** Scheduled Data Exports yalnızca **Transactions** (ve In-App Currency) beslemesi verir; müşteri ve abonelik durumu ayrı bir besleme değildir. İşlem satırları `refunded_at`, `reserved_subscriber_attributes` ve `custom_subscriber_attributes` (JSON) kolonlarını içerir; atıf özniteliklerinin bu JSON'da tam gelip gelmediği SP-03'te doğrulanır. Bu yüzden **ikisi birlikte** kullanılır: işlemler export'tan, müşteri/abonelik durumu ve eksik öznitelikler REST'ten.
- **İşlem yolu: Scheduled Data Exports**
  - Kullanıcının kendi S3, GCS veya Azure bucket'ına günlük CSV.gz ya da Parquet dosyası gelir. MIA bucket'ı salt okunur kimlikle tarar.
  - Plan koşulu: Eylül 2023 sonrası kayıtlar, legacy Grow/Pro ve Enterprise. Eski Free/Starter planında yoktur.
  - Transactions beslemesi artımlı olabilir ("new and updated"). MIA satır sürümlerini `updated_at` ile tutar; akışın kuralı `keyed_upsert` (işlem kimliği başına en yeni revizyon).
  - Kolonlar: `renewal_number`, USD ve yerel para biriminde brüt ve net fiyat, vergi, komisyon, `refunded_at`, abone öznitelikleri.
- **Durum yolu: REST** (her kurulumda; export planı yoksa işlemler de buradan)
  - Müşteri listesi `updated_since` filtresi desteklemez. MIA gece tam müşteri taraması yapar: abonelikler, işlemler ve öznitelikler, 480/dk sınırıyla.
  - Büyük kullanıcı tabanında bu yavaştır. Panel tahmini süreyi gösterir ve export yolunu önerir (SP-03).
- **Webhook yolu (isteğe bağlı):** Yalnızca MIA'nın herkese açık bir URL'si varsa. En az bir kez teslimat, 5 deneme, HMAC. Olaylar `raw.revenuecat__webhook_events`e yazılır ve export/REST ile tekilleştirilir.
- **Charts (isteğe bağlı):** `GET /charts/{name}` (41 grafik) → `core.vendor_charts`, `vendor_computed = true`.
- **Atıf alanları:** `$mediaSource`, `$campaign`, `$adGroup`, `$ad`, `$keyword`, `$creative`, `$appleAdsCampaignId`, `$appleAdsAdGroupId`, `$appleAdsKeywordId`, `$appleAdsAdId`, `$appleAdsOrgId`, `$appleAdsCountryOrRegion`, `$claimType`, `$conversionType`, `$supplyPlacement`. Atıf değerleri bir kez yazılınca değişmez. Hepsi `link.attribution_claims` ve `core.customer_attributes`e işlenir.
- **Bilinen sınırlar (`meta.caveats`):**
  - Apple Ads adları (kampanya, ad group, keyword) yalnızca RevenueCat'te "Advanced" entegrasyon açıksa gelir. Basic'te "Unspecified" görünür.
  - Eylül 2026'dan itibaren yaş veya cinsiyet hedefli ad group'lardan gelen kurulumlar `attribution:false` döner.

### 10.4 C-02 Adapty

- **Ana yol:** Kullanıcının S3 veya GCS bucket'ına günlük (04:00 UTC) CSV export. Önceki UTC gününün olayları + ayrı paywall ziyaretleri tablosu.
  - Kolonlar: `profile_id`, `customer_user_id`, `event_type`, `event_datetime`, işlem kimlikleri, USD ve yerel para biriminde gelir/proceeds/net/vergi, `attribution_*`, paywall ve A/B alanları, IDFA/IDFV.
  - Tekilleştirme `profile_event_id` veya işlem kimliğiyle yapılır.
  - Geçmiş: Adapty panelinden elle tarih aralığı export'u alınır; MIA bucket'ta bulduğu her dosyayı içe alır.
  - Plan koşulu (SP-15).
- **Analytics Export API** (isteğe bağlı, vendor): `POST /api/v1/client-api/metrics/{analytics|cohort|conversion|funnel|ltv|retention}`, uygulama başına anahtar, uygulama başına 2 istek/sn → `core.vendor_charts`.
- **Sunucu API'sinde toplu liste yoktur.** REST taraması bu yüzden mümkün değildir.

### 10.5 C-03 Superwall

- **Query API:** `POST https://api.superwall.com/v2/organizations/{org}/query` adresine salt okunur ClickHouse SQL gönderilir.
  - Bütün planlarda var. Sorgu başına 300 sn ve 20 GB okuma sınırı.
  - Tablolar: `sw.events_rep` (ham SDK olayları), `open_revenue.attributed_events_by_ts_rep` (işlemler), `sw.subscription_status_rep`, `sw.user_attributes_rep`, `sw.user_aliases_rep`, `sw.applications_rep`, saatlik özetler.
  - Bazı tablolar en güncel satır sürümü için `FINAL` gerektirir.
- **Strateji:** Saatlik artımlı çekim. Zaman damgası filigranı + 48 saat örtüşme; olay kimliğiyle tekilleştirme. Geçmiş, 20 GB sınırının altında kalacak tarih parçalarıyla çekilir.
- **Webhooks v2:** Svix üzerinden, isteğe bağlı ve yalnızca herkese açık URL varsa.
- **Not:** Superwall'un saatlik özet tabloları kaynağın kendi toplamasıdır; `vendor_computed` etiketi taşır.

### 10.6 C-04 App Store Connect

- **Kimlik:** ES256 JWT, `aud = appstoreconnect-v1`. Çoğu uç nokta 20 dakikadan uzun ömürlü token'ı reddeder; MIA her çalıştırmada token üretir.
  - Analytics rapor isteğini **ilk kez oluşturmak için Admin rolü** gerekir. Sonrasında indirmek için "Sales and Reports" veya "Finance" rolü yeterlidir.
  - Panel, Admin anahtarıyla bir kez kurulum yapıp sonra daha dar bir anahtara geçmeyi önerir (D-13).
- **Hız sınırı:** API anahtarı başına kayan saatte 3.500 istek (`X-Rate-Limit` başlığı).
- **Sales & Trends** (`/v1/salesReports`, gzip TSV):
  - Rapor türleri: SALES/SUMMARY (günlük), SUBSCRIPTION, SUBSCRIPTION_EVENT, SUBSCRIBER (günlük, sürüm 1_3).
  - Günlük raporlar ertesi gün ~08:00 PT'de hazır olur. Günlük, haftalık ve aylık raporlar 1 yıl saklanır, yıllık raporlar 10 yıl.
  - Yeni kullanıcı için geçmiş en fazla 365 gün (günlük) + yıllık raporlar.
  - Her dosya değişmez kabul edilir; anahtarı (vendor, tür, sıklık, tarih, sürüm).
- **Analytics Reports API:**
  - Bağlantı anında `ONGOING` istek oluşturulur (ilk veri 24-48 saat içinde) ve bir `ONE_TIME_SNAPSHOT` alınır.
  - Kategoriler: App Store engagement (impressions, page views, taps; kaynak türü ve ülke kırılımı), commerce (Downloads, Purchases, Subscription Event/State), app usage (Sessions, Crashes, Installations/Deletions; yalnızca opt-in kullanıcılar).
  - Apple'a göre commerce abonelik raporları eski Sales & Trends abonelik raporlarının yerini alıyor. İkisi de çekilir; katalogda not düşülür.
  - **Düzeltme kuralı:** Aynı `Date` için daha yeni `processingDate` taşıyan instance eski satırların **yerine geçer**. Instance'lar toplanmaz. Akışın kuralı `replace_scope` (kapsam: rapor × `Date`); revizyon sırası `processingDate`. Yeni instance'ta olmayan satır `core`'dan çıkar (V-02).
  - Gizlilik: 5'ten az kullanıcılı satırlar düşürülür, gürültü eklenir (V-05).
  - Geçmiş derinliği belirsiz; instance'ların ~35 günde düştüğü bildiriliyor (SP-06).
  - Uzun süre kullanılmayan isteğin durdurulması (`stoppedDueToInactivity`) izlenir ve gerekirse istek yeniden oluşturulur.
- **Finance:** Aylık, bölge başına (parametre ayrıntıları SP-06 kapsamında).
- **Yorumlar:** `/v1/apps/{id}/customerReviews`. En yeniden geriye, son görülen kimliğe kadar okunur.

### 10.7 C-05 Google Play

- **Kimlik:** Service account. Play Console'da kullanıcı olarak davet edilir.
  - Toplu raporlar için "View app information" (Global), finansal raporlar için "View financial data" (Global).
  - Kapsamlar: `devstorage.read_only`, `playdeveloperreporting`, `androidpublisher`.
- **GCS rapor bucket'ı** (`gs://pubsite_prod_rev_*`, aylık CSV, UTF-16):
  - `stats/installs/` (sürüm, operatör, ülke, cihaz, dil, OS kırılımları)
  - `stats/ratings/`, `stats/crashes/`
  - `stats/store_performance/` (ülke ve trafik kaynağı)
  - `reviews/`, `sales/`, `earnings/` (her ayın ~5'i), `financial-stats/subscriptions/`, `subscriptions/cancellations/`
  - **Strateji:** Günlük nesne listesi. GCS `generation` değişen dosya yeniden indirilir. İçinde bulunulan ve önceki ayın dosyası her seferinde tamamen değişir; her indirme yeni sürümdür.
  - UTF-16 → UTF-8. Kolon sayısına güvenilmez; başlık adıyla eşleme yapılır.
  - Geçmiş: bucket'taki her şey.
- **Play Developer Reporting API:** Yalnızca vitals (crash, ANR, yavaş açılış…). Günlük (America/Los_Angeles) veya saatlik (UTC). 10 QPS. Kurulum ve edinme verisi yoktur; tek kaynak bucket'tır.
- **Android Publisher API:**
  - Voided purchases: son 30 gün, 30 günlük örtüşmeyle günlük çekim.
  - Yorumlar API'si yalnızca son 7 günü verir; esas kaynak bucket'tır.

### 10.8 C-06 Firebase / GA4 (standart mod)

- **Kimlik:** Service account mülke kullanıcı olarak eklenir; ya da OAuth.
- **API:** Data API `v1beta` (runReport, runRealtimeReport); `runFunnelReport` hâlâ **`v1alpha`**.
  - runReport istek başına en fazla 250.000 satır döndürür.
  - Kohort: `cohortSpec`, yalnızca `firstSessionDate`.
- **Kota (standart mülk):** Mülk başına günde 200.000 token, saatte 40.000. Proje × mülk başına saatte 14.000. 10 eşzamanlı istek. Saatte 120 "potansiyel eşikli" istek. MIA her yanıtta `returnPropertyQuota` ile kalan kotayı izler ve kova politikasını buna göre ayarlar.
- **Varsayılan rapor tanımları** (`meta.ga4_report_defs`; az boyutlu tutulur ki eşikleme ve "(other)" satırları azalsın):
  1. Gün × olay adı × platform × uygulama sürümü → `eventCount`, `activeUsers`
  2. Gün × ülke × platform → `activeUsers`, `newUsers`, `totalRevenue`, `totalAdRevenue`
  3. Gün × `firstUserSource`/`firstUserMedium`/`firstUserCampaignName` × platform → `newUsers`, `activeUsers`
  4. Gün × `firstUserGoogleAdsCampaignName` × ülke → `newUsers`
  5. Kohort (`firstSessionDate`, günlük, 30 gün) × `firstUserCampaignName` → `activeUsers`
- **İsteğe bağlı raporlar:** Ajan `source_query_ga4` aracıyla kendi rapor veya huni tanımını çalıştırabilir (§11.5). Sonuç `core.ga4_report_rows`e (yeni `report_def_id` ile) yazılır ve kaydedilen tanım isteğe bağlı olarak takvime eklenir. Kota koruması: araç başına token bütçesi.
- **Tazelik ve düzeltme:** Günlük veri ~12 saatte gelir. İşleme 24-48 saat sürebilir, bazı veriler 7 gün geç gelir. Anahtar olay atfı 12 güne kadar değişir. Bu yüzden düzeltme penceresi 14 gündür. Eşikleme, örnekleme ve "(other)" bayrakları her satırda saklanır (V-05).
- **Saklama:** Olay düzeyi veri 2 veya 14 ay saklanır ve bu yalnızca huni ile keşifleri etkiler. Toplu runReport daha eski veriyi de döndürebilir.

### 10.9 C-07 Firebase / BigQuery köprüsü (derin mod, isteğe bağlı)

- **Ön koşul:** Kullanıcının Firebase projesinde BigQuery export açık. Günlük export önerilir; streaming export ücretlidir ve atıf alanları eksiktir.
- **Okuma yolu:** BigQuery **Storage Read API** (Arrow) ile `events_YYYYMMDD` doğrudan Parquet'e yazılır. Ayda 300 TiB'a kadar okuma ücretsizdir. Kolon seçimi ve basit satır filtresi desteklenir.
  - Ağ çıkışı ücreti belirsizdir (SP-05).
  - Yedek yol: extract job ile kullanıcının GCS bucket'ına Parquet (işleme ücreti yoktur) ve indirme. GCS çıkışı ilk 100 GB/ay ücretsiz (Kuzey Amerika), sonrası ~$0,12/GiB.
- **Düzeltme:** Geç gelen olaylar 3 güne kadar günlük tabloya eklenir. Bu yüzden D-1…D-3 yeniden çekilir.
- **Uyarılar** (panel ve `meta.caveats`):
  - Sandbox'ta tablolar 60 günde silinir. MIA günlük çekmezse veri kaybolur.
  - Standart mülkte günlük export limiti 1M olay/gündür. Aşılırsa export durur ve geçmiş günler yeniden işlenmez.
  - BigQuery'deki tabloyu kısa ömürlü yapmak (ör. 7 gün tablo sonlanma süresi) maliyeti ~0'da tutar. Panel bunu önerir ama kullanıcının yerine yapmaz.
- **Şema:** GA4 BigQuery şeması olduğu gibi ham katmana; `core.firebase_events`e normalize (params ve user_properties MAP olarak).

### 10.10 C-08 Google Ads

- **Sürüm:** v26.1 (2026-10-28). Sürüm sabiti T-08.
- **Kimlik:**
  - Developer token 2026-09-09'da kaldırıldı; gönderilse de yok sayılıyor. Gelecek bir sürümde tamamen reddedilecek; MIA göndermez.
  - Erişim düzeyi, OAuth kimliğini veren Google Cloud projesinden gelir:
    - Test: yalnızca test hesapları.
    - Explorer: üretim hesaplarında ~2.880 işlem/gün; çoğu durumda otomatik onay.
    - Basic: 15.000 işlem/gün; marka doğrulaması gerekir.
    - Standard: sınırsız; manuel inceleme.
  - Tek kullanıcı için Explorer + `SearchStream` yeterlidir (her istek tek işlem, sayfalar sayılmaz). Panel rehberi bunu anlatır.
  - **Bilinen davranış:** OAuth izin ekranı "Testing" durumundaysa refresh token 7 günde düşer. Kurulum rehberi "In production" durumunu (doğrulanmamış uygulama uyarısıyla) zorunlu adım olarak verir; bağlantı testi `invalid_grant` görünce ilk olası neden olarak bunu gösterir.
- **Okuma:**
  - Kampanya filtresi: `advertising_channel_type = MULTI_CHANNEL` ve alt türler `APP_CAMPAIGN`, `APP_CAMPAIGN_FOR_ENGAGEMENT`, `APP_CAMPAIGN_FOR_PRE_REGISTRATION`.
  - Kaynaklar: `campaign`, `ad_group`, `ad_group_ad_asset_view` (asset düzeyi), `app_top_combination_view`.
  - Dönüşümler `segments.conversion_action` kırılımıyla. Ülke: `segments.geo_target_country`. Gecikme: `segments.conversion_lag_bucket`. iOS: `metrics.sk_ad_network_installs`, `segments.sk_ad_network_fine_conversion_value`.
- **Geçmiş:** Günlük, haftalık ve saatlik segmentler 37 ay; aylık ve üzeri 11 yıl.
- **Düzeltme ve atıf penceresi:** Yayın gecikmesi için 3 gün; atıf olgunluğu için pencere, kullanıcının dönüşüm eylemlerinin `click_through_lookback_window_days` değerinden türetilir (90 güne kadar). Ayrıca aylık derin uzlaştırma.
- **Değişiklik geçmişi:** `change_event` (son 30 gün; birkaç dakika gecikmeli; Editor değişiklikleri kapsam dışı) → `core.ad_change_events`, günlük çekim (V-06).
- **Yazma (§12.2):**
  - Kampanya, ad group ve reklam durumu.
  - Kampanya bütçesi (App kampanyalarında bütçe paylaşılamaz).
  - tCPA/tROAS **değeri** (strateji türü değiştirilemez: App kampanyasında `bidding_strategy_goal_type` oluşturulurken sabitlenir, portföy stratejisi yasaktır).
  - Konum hedefleme (`CampaignCriterion` ekle/çıkar).
  - App kampanyasında ad group duraklatma (SP-09).
  - Legacy App kampanyaları yalnızca arayüzden yönetilir; MIA yazma işlemini reddeder.
- **Kotalar:** Mutate işlemi işlem sayısı kadar sayılır; istek başına en fazla 10.000. Yanıt sınırı 64 MB.

### 10.11 C-09 Meta Ads

- **Sürüm:** Graph/Marketing API v26.0 (2026-07-29). Sürümler ~12-13 ay yaşar. Sürüm sabiti T-08; geçiş bir P-dışı bakım işidir (R-01).
- **Kimlik:**
  - Kullanıcının kendi Business Manager'ındaki system user token'ı.
  - Yalnızca kendi reklam hesapları için `ads_read` / `ads_management` Standard erişimi yeterlidir; **App Review gerekmez**.
  - Varsayılan "Limited Access" katmanı yoğun hız sınırına sahiptir. "Full Access" için App Review, 15 günde 500+ çağrı ve %15'in altında hata oranı gerekir. Limited katmanın yeterliliği SP-02 ile ölçülür.
  - Limited katmanda 1 system user + 1 admin system user.
- **Insights:**
  - Hesap, kampanya, set ve reklam düzeyi. Async iş: POST → `report_run_id` → "Job Completed"a kadar yoklama (iş 1 saate kadar sürebilir, kimlik 30 gün geçerli).
  - Kırılımlar: `country` (`action_type` ile birleşebilir), SKAN için `skan_conversion_id`/`skan_campaign_id`.
  - Atıf pencereleri: `1d_click`, `7d_click`, `28d_click`, `1d_ev`, `1d_view`. `7d_view` ve `28d_view` 2026-01-12'de kaldırıldı.
  - Veri hesabın saat diliminde. 15 dakikada bir tazelenir ve **28 gün sonra değişmez** → düzeltme penceresi 28 gün.
  - 13 aydan eski başlangıç tarihiyle kırılım kullanılırsa reach/frequency düşer. En fazla 37 ay geri gidilir.
- **Varlıklar:** Kampanya, set ve reklam alanları (durum, bütçe, teklif, hedefleme özeti, `promoted_object`) günlük ve her yazma işleminden sonra okunur → `hist.ad_entity_changes`.
- **Hız sınırı (Business Use Case):**
  - Reklam hesabı başına saatlik `ads_management` puanı = (Limited'da 300 / Full'da 100.000) + 40 × aktif reklam. Okuma 1, yazma 3 puan.
  - **Bir setin bütçesi saatte en fazla 4 kez değişebilir** (hata 613/1487632); action engine bunu kendisi zorlar.
  - Insights için `X-FB-Ads-Insights-Throttle` başlığı izlenir.
- **Yazma (§12.2):**
  - Durum.
  - `daily_budget`: Advantage kampanya bütçesi açıksa kampanyada, değilse sette.
  - `bid_strategy` + `bid_amount` / `roas_average_floor`. iOS 14.5 kampanyalarında bu limitler en az 3 gün çalışmalıdır.
  - Set `targeting.geo_locations`. Tüm hedefleme nesnesinin değişip değişmediği SP-02'de doğrulanır; MIA her zaman tüm nesneyi okuyup yalnızca ülke alanını değiştirerek geri yazar.
- **Advantage+ gerçeği (2026-10-30'da doğrulandı):** Meta, v25.0'dan itibaren (2026-05-19'dan sonra bütün sürümlerde) eski Advantage+ Shopping/App kampanyalarının (ASC/AAC) Marketing API ile **oluşturulmasını ve güncellenmesini** kapattı; ECBC'li olanlar v26.0'a kadar düzenlenebilir, kalanlar v26.0'da durdurulur. Yeni yapıdaki Advantage+ app kampanyalarında bütçe, hedef kitle ve yerleşim otomatiktir.
  - Okuma: `core.ad_campaigns`/`core.ad_sets` bu alanları taşır: `smart_promotion_type`, `advantage_state`, bütçe düzeyi, hedefleme modu.
  - Yazma: `actions_capabilities` her kampanya türü için hangi işlemlerin API ile mümkün olduğunu SP-02 sonuçlarına göre bildirir. API reddederse işlem `manual_required` yedeğine düşer (§12.1).
  - Advantage+ yapısında ülke hedeflemesi ve set düzeyi teklif her zaman mümkün olmayabilir; MIA tüm hedefleme nesnesini okuyup yalnızca ülke alanını değiştirerek yazar, desteklenmiyorsa reddeder.
- **Insights kotası ve geçmiş veri:** Limited katmanda ayrıca saatlik Insights kotası (600 + 400 × aktif reklam) ve uygulama düzeyi Insights kısıtı (hata 4, alt kodlar 1504022/1504039) vardır. Geçmiş çekim gün ve kampanya parçalarına bölünür; "daha az veri iste" hatasında parça küçültülür. Metrik setleri saklama süresine göre ayrılır (toplamlar 37 ay; tekil sayımlar ve saatlik kırılımlar 13 ay; frequency 6 ay). Önce son 30 gün, sonra geriye doğru.
- **Meta Install Referrer:** MIA bunu uygulamada çözmez (SDK yok). Uygulamanın çözüp RevenueCat özniteliği veya Firebase kullanıcı özelliği olarak yazdığı değerler varsa `link.attribution_claims`e `meta_install_referrer` olarak taşınır.

### 10.12 C-10 Apple Ads

- **Sürüm: Apple Ads Platform API 1.0** (`https://api.ads.apple.com/v1/`). Ağustos 2026'da yayınlandı. Campaign Management API v5'in yerine geçer; **v5 2027-01-26'da kapanır. MIA yalnızca Platform API'yi kullanır (D-14).**
- **Kimlik:**
  - OAuth2 client credentials. Kullanıcı ES256 (prime256v1) anahtar çifti üretir ve açık anahtarı Account Settings > API'ye yükler.
  - Client secret bir JWT'dir: `aud = https://appleid.apple.com`, ömrü 180 günden kısa. MIA bunu yeniler ve sona yaklaşınca panelde gösterir.
  - Token: `appleid.apple.com/auth/oauth2/token`, `scope=searchadsorg`, 1 saat geçerli.
  - Her istekte `X-AP-Context: adAccountId=…` başlığı.
  - Roller: okuma için "API Account Read Only" veya "Limited Access: API Read Only"; yazma için "API Read & Write". App Review yoktur.
- **Raporlar:** `POST /v1/reports/apps/{campaigns|adgroups|ads|keywords|searchterms}/query`
  - Günlük: istek başına 90 gün. Saatlik: 7 günlük aralık, son 365 gün içinde; reklam ve arama terimi düzeyinde yoktur.
  - `groupBy`: `countryOrRegion`, `deviceClass`, `ageRange`, `gender`, `adminArea`, `locality`. Sayfa başına 5.000 satır.
  - Arama terimleri yalnızca organizasyon saat diliminde (ORTZ) gelir.
- **Arama terimi popülerliği:** Platform API'nin ülke ve tür bazında arama terimi popülerlik ve sıralama uç noktası → `core.asa_search_term_popularity` (haftalık/aylık; saklama şemaya göre). Keyword keşfi (Q-05) için.
- **Değişiklik geçmişi:** Audit/change history uç noktaları (6 ay) → `core.ad_change_events` (V-06).
- **Gösterim payı:** `POST /v1/insights/apps/impression-share/query`. Senkron; günlük 30 gün veya haftalık 4 hafta, UTC. Düşük/yüksek pay, `rank`, `searchPopularity1to5`.
- **Hız sınırı:** Sayı yayımlanmıyor. `RateLimit-*` başlıkları ve 429'da `Retry-After`.
- **Yazma (§12.2):**
  - `PUT /v1/campaigns/{id}`: `status`, `dailyBudget`, `targeting.countryOrRegion`.
  - `PUT /v1/adgroups/{id}`: `status`, `bidStrategy` (`MANUAL_CPT` + `bid`). `MAX_CONVERSIONS`'ta keyword teklifleri yok sayılır; MIA bunu doğrulamada uyarır.
  - Keyword: ekleme, durum, teklif. Negatif keyword: `/v1/negative-keywords`.
- **AdServices:** Uygulamanın token'ı Apple'a göndermesi RevenueCat üzerinden olur. Dönen alanlar (`campaignId`, `adGroupId`, `keywordId`, `adId`, `countryOrRegion`, `conversionType`, `claimType`…) RevenueCat öznitelikleriyle MIA'ya gelir (C-01).

### 10.13 C-11 TikTok Ads

- **Sürüm:** API for Business v1.3 (`business-api.tiktok.com/open_api/v1.3/`).
- **Önemli kısıt (R-03):** TikTok bireysel geliştiricileri kabul etmiyor. Doğrulanmış şirket alan adlı e-posta ve şirket web sitesi gerekiyor. Her MIA kullanıcısı kendi geliştirici uygulamasını açar; inceleme 2-3 iş günü sürer. Panel bunu kaynak kartında açıkça yazar. BubiApps için SP-11.
- **Kimlik:** Reklamveren yetkilendirmesi → `auth_code` (1 saat, tek kullanımlık) → kalıcı access token (süresi dolmaz; reklamveren iptal edebilir).
- **Rapor:** `GET /report/integrated/get/`
  - `data_level`: AUCTION_CAMPAIGN, AUCTION_ADGROUP, AUCTION_AD.
  - `stat_time_day` ile istek başına 30 gün; `country_code` boyutu var. Sayfa başına en fazla 1.000 satır. Büyük işler için async görev uç noktası.
  - Gerçek zamanlı veri ertesi gün düzeltilir; bazı metrikler ~16 saat gecikir. Yayın düzeltmesi 2 gün; atıf olgunluğu için etkileşim tarihli raporlarda ayrı, daha uzun pencere (SP-11) ve aylık derin uzlaştırma.
- **Hız sınırı:** Uygulama başına Basic 10 QPS / 600 QPM / 864.000 QPD. 40100 hatası: dakika sınırında 5 dk bekleme, günlük sınırda 00:00 UTC'ye kadar.
- **Yazma (§12.2):**
  - Durum: `/campaign|adgroup|ad/status/update/`.
  - Bütçe: `/campaign/update/` ve `/adgroup/budget/update/`. CBO açıksa set bütçesi değişmez.
  - Teklif: `/adgroup/update/` → `bid_price`, `conversion_bid_price`, `deep_cpa_bid`, `roas_bid` (0,01-10).
  - Konum: `location_ids` (en fazla 3.000).

### 10.14 C-12 AdMob

- **Kimlik:** Yalnızca OAuth2. Service account desteklenmiyor (resmî olarak SP-13). Kapsamlar `admob.readonly` ve `admob.report`. OAuth istemcisi "Testing" modundaysa refresh token 7 günde düşebilir; rehber "In production" yayın durumunu önerir.
- **Raporlar:**
  - `networkReport:generate`: boyutlar DATE, APP, AD_UNIT, AD_TYPE, COUNTRY, FORMAT, PLATFORM, APP_VERSION_NAME…; metrikler ESTIMATED_EARNINGS (micros), IMPRESSIONS, IMPRESSION_RPM, CLICKS, AD_REQUESTS, MATCHED_REQUESTS.
  - `mediationReport:generate`: ek boyutlar AD_SOURCE, AD_SOURCE_INSTANCE, MEDIATION_GROUP.
  - İstek başına 100.000 satır, akışlı yanıt. Saat dilimi America/Los_Angeles.
- **Düzeltme:** Tahmini kazanç sonradan kesinleşir → 30 günlük pencere. Kota ve geçmiş derinliği SP-13.
- **Yetenek sınırı:** AdMob raporlarında kullanıcı, kampanya veya kurulum kohortu boyutu yoktur; kampanya bazında reklam geliri **bu kaynaktan çıkmaz** (`meta.capabilities`). Derin modda Firebase `ad_impression` olayları (impression düzeyi gelir) ya da MAX user-level verisi ve MMP reklam geliri akışları bu boşluğu doldurabilir.

### 10.15 C-13 AppLovin MAX

- **Revenue Reporting API:** `GET https://r.applovin.com/maxReport?api_key=…`
  - Kolonlar: `day`, `hour`, `application`, `package_name`, `platform`, `country`, `ad_format`, `network`, `max_ad_unit_id`, `impressions`, `estimated_revenue`, `ecpm`…
  - Tarihler **45 günlük pencere içinde** olmalı; saatlik veri 30 gün. UTC.
- **User-Level Ad Revenue API:** `GET https://r.applovin.com/max/userAdRevenueReport` → CSV bağlantısı.
  - Kolonlar: ad unit, IDFA/GAID, IDFV, User Id, gösterim, gelir (USD).
  - Ertesi gün 08:00 UTC'de hazır olur, **45 gün** saklanır.
  - Varsayılan `aggregated=true` (kullanıcı başına satır); gösterim düzeyi isteğe bağlıdır (hacim).
- **Strateji (V-06):** Her gün ~09:00 UTC'den sonra çekilir; kaçırılan gün 45 gün dolmadan tamamlanır. `ecpm` kaynağın kendi değeridir (`vendor_reported`).

### 10.16 C-14 AppsFlyer

- **Kimlik:** V2 bearer token. 2026-03-10'dan önce oluşturulan token'lar iptal edildi; rehber yeni token ister.
- **Plan gerçeği:** Ücretsiz "Zero" planı **atıf ölçmüyor** (yalnızca tıklama ve gösterim). Ham Pull API veriye ancak paket içeriyorsa erişilir. MIA planı test çağrısıyla algılar ve yalnızca erişilebilen akışları açar.
- **Aggregate Pull API:** geo-by-date, partners-by-date, daily. Aralık 3 gün ve üzeriyse uygulama başına günde 24 çağrı. 25 ay geçmiş. Maliyet verisi yalnızca UA.
- **Raw Pull API:** `installs_report/v5`, in-app events, organic, uninstalls, ad revenue. CSV, en fazla 1M satır; sınıra eşitse saat parçalarına bölünür. Uygulama başına günde installs için 24, events için 12 çağrı. Kurulumlar son 90 günün 60'ı, olaylar 31'i için alınabilir (V-06).
- **Düzeltme:** Aggregate 14 gün; raw D-1 + bir gün örtüşme.

### 10.17 C-15 Adjust

- **Report Service API:** `GET https://automate.adjust.com/reports-service/report`, Parquet çıktısı.
  - Boyutlar: app, partner, network, campaign, country, os…
  - `cohort_maturity` açıkça verilir, `attribution_source` first/dynamic.
  - IP başına 50 istek/sn.
- **Ham veri:** Pull API yoktur. Kullanıcı Adjust'ın bulut yüklemesini kendi S3/GCS bucket'ına yönlendirirse MIA saatlik CSV'leri içe alır.
- **Düzeltme:** 14 gün. Plan ve geçmiş derinliği SP-15.

### 10.18 C-16 Tenjin

- **Reporting Metrics API:** Token "Reporting Metrics API" izniyle oluşturulur. Tablolar: `app_report`, `campaign_report`, `ad_revenue_report`, `sk_ad_network_report`, `campaign_cohort_report`, `campaign_country_report`, `ad_placement_report`.
  - Uç nokta ayrıntısı SP-15. Ücretsiz planda API erişimi belirsiz.
  - Düzeltme: 7 gün, kohort tabloları 37 gün.
- **DataVault (ücretli SQL erişimi):** Ertelenmiş connector.
- **Not:** Kohort tabloları Tenjin'in kendi hesaplamasıdır (`vendor_computed`).

### 10.19 C-17 ECB döviz kurları

- **Kaynak:** Avrupa Merkez Bankası günlük referans kurları (XML/CSV). Kimlik gerekmez.
- **Kapsam:** EUR bazlı ~30 para birimi; 1999'dan beri. Günlük ~16:00 CET'te yayımlanır.
- **Kullanım:** `core.fx_rates`. Çapraz kur hesaplaması ajanındır (U-01). Katalog örneği yalnızca birleştirme anahtarını gösterir.
- **Not:** ECB'de olmayan para birimleri için kaynak eklemek ertelenmiş karardır.

---

## 11. MCP sunucusu

### 11.1 Protokol ve bağlantı

- **Spec:** MCP 2026-07-28 (durumsuz; `server/discover` zorunlu) + 2025-11-25 geriye uyumluluğu. Python SDK `mcp` 2.x, `MCPServer` sınıfıyla (eski `FastMCP` adı v2'de kaldırıldı).
- **Yerel köprü:** `mia mcp-stdio` (P3): yalnızca stdio destekleyen istemciler ve Claude Desktop için, yerel HTTP uç noktasına aynı bearer token'la bağlanan küçük bir stdio köprüsü; sonra `.mcpb` paketi. Böylece Claude Desktop, MIA'yı internete açmadan `127.0.0.1` üzerinden kullanır. İnternete açmak yalnızca claude.ai web ve ChatGPT için gerekir ve isteğe bağlıdır.
- **Transport:** Yalnızca streamable HTTP, `/mcp`. Eski HTTP+SSE desteklenmez. FastAPI'ye `mcp.streamable_http_app()` ile mount edilir. Lifespan içinde `session_manager.run()` çalışır.
- **Durumsuzluk ve tutamaçlar:** Çağrılar arası durum yalnızca açık kimliklerle taşınır: `proposal_id`, `query_id` (büyük sonucun sayfaları), `report_run_id`. Bu durumsuz spec'le birebir uyumludur.
- **Liste sırası:** `tools/list` deterministik sıralıdır ve önbellek ipuçları (`ttlMs`) verilir.

### 11.2 Kimlik doğrulama

| Yol | Kimin için | Ayrıntı |
|---|---|---|
| **Bearer token** (varsayılan, v1 P3) | Claude Code, Cursor, Codex CLI, Gemini CLI | Panelde token oluşturulur ve iptal edilir. Kapsamlar: `read` (okuma araçları) ve `propose` (öneri ve senkron isteği). Proje kısıtı: "bütün projeler" (varsayılan; portföy kapsamı dahil) ya da seçili projeler. Token'ın yalnızca hash'i saklanır. Panel her istemci için hazır yapılandırma satırını üretir (ör. `claude mcp add --transport http mia https://…/mcp --header "Authorization: Bearer …"`). |
| **OAuth 2.1** (P10) | claude.ai / Claude Desktop özel bağlayıcılar, ChatGPT geliştirici modu | MIA kendi küçük yetkilendirme sunucusunu taşır: RFC 9728 korunan kaynak meta verisi, `401 + WWW-Authenticate`, PKCE, RFC 8707 kaynak göstergesi, RFC 9207 `iss`. İstemci kaydı: Client ID Metadata Documents (CIMD) + ön kayıt. DCR spec'te kullanımdan kalktı; uyumluluk için isteğe bağlı açılır. Onay ekranı = panel girişi (tek kullanıcı). Herkese açık HTTPS URL gerektirir (§7.5). |

**Kural (S-03):** MCP uç noktası hiçbir yapılandırmada kimliksiz açılmaz. Yerel kurulum da buna dahildir.

### 11.3 Sunucu talimatları (`instructions`)

`server/discover` yanıtındaki talimat metni `mia/mcp/instructions.md` dosyasında yaşar (İngilizce, ≤ 2.500 token). İçerik başlıkları:

1. **MIA nedir ve ne değildir:** Veri katmanı; metrik hesaplamaz; bütün hesaplama sende (ajanda).
2. **Nasıl başlanır:** Kullanıcının bahsettiği projeyi `project_resolve` ile bul (emin değilsen `projects_list` ile seçenekleri göster ve sor) → `project_overview` → `catalog_list` → `catalog_describe` → `sql_query`. Her çağrıda `project` ver. Birden çok projeyi kıyaslaman gerekiyorsa `scope: "portfolio"` iste ve bunu kullanıcıya söyle.
3. **Köken disiplini:** Cevabında kullandığın tabloları, son çekim zamanını ve `meta.caveats` uyarılarını belirt.
4. **Zaman ve para:** `source_date`/`source_tz` farkları; para birimleri karışık olabilir, `core.fx_rates` ile kendin çevir.
5. **Düzeltme ve olgunluk:** Son N gün kaynakta değişebilir (`meta.streams.restatement_days`). Yeni kohortların geliri henüz birikmemiştir; sonuç çıkarırken bunu açıkça belirt.
6. **Atıf ve yetenekler:** `link.attribution_claims` bir kullanıcı için birden çok iddia içerebilir; MIA hakemlik yapmaz. Bir soruya cevap vermeden önce `meta.capabilities`e bak: hangi kaynakla hangi soru türü (toplu / kullanıcı bazında / yok) cevaplanabilir. Veri bir soruyu desteklemiyorsa bunu açıkça söyle; gözlemi nedensellik gibi sunma.
7. **Eşleşme sorunları:** Kimlik veya atıf eşleşmesi zayıfsa nedenini veride göster, uygulamanın bağlı reposunu (`repo_*`) incele, ilgili platformun **güncel resmî dokümanını** araştır ve kullanıcıya kurulumunu düzeltmesi için güncel, uygulanabilir talimat ver. MIA'nın sabit bir tarif dokümanı yoktur.
8. **Yazma:** Önce `live_entity_get` ile güncel durumu oku. `actions_capabilities` sınırlarına uy. `actions_propose` ile gerekçe ve kanıt sorgularını ekle. Onay yalnızca insan tarafından panelde verilir; onay isteme, onayı simüle etme.
9. **Kod:** Huni veya paywall sorusunda ilgili ekranın kodunu `repo_search`/`repo_read` ile incele; dosya ve satır referansı ver.
10. **Sınırlar:** Sorgu zaman aşımı, satır sınırı, GA4 kotası; büyük sonuçlarda toplama veya filtreyi SQL'de yap.

Talimat metni kural tablosu, eşik değeri ve "şu durumda kapat" türü sabit karar cümlesi içermez (§3.3). `instructions:lint` bunu yasak kalıp listesiyle denetler.

### 11.4 Sorgu sandbox'ı (S-02)

- **Çalıştığı yer:** Query worker süreci, yayımlanmış kuşak (§7.3). Yalnızca `raw`, `core`, `hist`, `link` ve `meta` şemaları vardır. `state.sqlite` hiçbir zaman ATTACH edilmez.
- **DuckDB ayarları** (worker örneği açılırken bir kez uygulanır, sonra `lock_configuration = true`):
  - `enable_external_access = false`, `allowed_directories` = yalnızca lake kökü
  - `autoinstall_known_extensions = false`, `autoload_known_extensions = false`, `allow_community_extensions = false`
  - `memory_limit`, `threads` (§17), `max_temp_directory_size`, `max_execution_time` (sorgu zaman aşımı)
- **Proje kapsamı (U-09):** Filtreli görünüm tek başına güvenlik sınırı değildir (katalog nitelikli adlar, tablo fonksiyonları, istatistikler). Bu yüzden:
  - **Yetki farkında SQL derleyici:** Sorgu ayrıştırılır (sqlglot, DuckDB lehçesi). Her ilişki ve fonksiyon izin listesine göre çözülür. Ajan yalnızca proje kapsamlı mantıksal adları (`core.ad_campaigns` vb.) kullanabilir; derleyici bunları `project_id = <proje>` filtreli fiziksel ifadelere yeniden yazar. Katalog nitelikli adlar, `information_schema`/`duckdb_*` sistem görünümleri, dinamik SQL ve izin listesi dışı fonksiyonlar reddedilir.
  - **Karışık çekimler:** Birden çok projeyi içeren hesap düzeyi çekimler (`raw`) proje kapsamında **satır düzeyinde** filtrelenir; filtrelenemeyen ham akışlar proje kapsamında görünmez (yalnızca portföyde).
  - **Önbellek ve tutamaçlar:** `query_id` ve önbellekli sonuçlar token + proje + yetki sürümüne bağlıdır; başka token veya projeyle açılamaz.
  - **Kapsam dışı yüzeyler:** `catalog_describe` örnek satırları, `meta.*`, MCP kaynakları, öneri kanıtları ve hata mesajları da proje filtresinden geçer.
  - `scope: "portfolio"` yalnızca portföy izni olan token'la mümkündür.
- **SQL ön denetimi:** Ayrıştırıcıyla tek ifade kontrolü. Yalnızca `SELECT`/`WITH`/`DESCRIBE`/`SUMMARIZE`/`EXPLAIN` izinli. `COPY`, `ATTACH`, `INSTALL`, `LOAD`, `PRAGMA`, `SET`, `CREATE`, `INSERT`, `UPDATE`, `DELETE`, `EXPORT`, `CALL` yasak. Dosya okuma fonksiyonları (`read_*`, `glob`) reddedilir.
- **Sınırlar:**
  - Zaman aşımı: varsayılan 30 sn, en fazla 120 sn (`max_execution_time`; yedek olarak `interrupt()`).
  - **Token bütçesi** (istemciler büyük çıktıyı keser; Claude Code varsayılanı 25.000 token): yanıt varsayılan ~8.000, en fazla ~20.000 token'a sığacak şekilde satır sayısı ayarlanır; fazlası `query_id` ile token bazında sayfalanır ve "SQL'de filtrele/topla" uyarısı döner.
  - Köken bilgisi kısa haliyle **yanıtın başındadır**; kesilme onu düşürmez.
  - Sonuç metin olarak kompakt tablo (CSV benzeri) döner; JSON'un tam metin kopyası tekrarlanmaz. `structuredContent` destekleyen istemciler için yapısal sonuç ayrıca verilir.
- **Köken eki:** Her sonuç dokunduğu tabloları (plan analizinden), bu tabloların `meta.streams` tazeliğini ve ilgili `meta.caveats` kayıtlarını ekler (U-03).
- **Kanıt:** `sandbox:test` kapısında 40'tan fazla kötü niyetli sorgu (dosya okuma, uzantı yükleme, çoklu ifade, sonsuz döngü CTE, bellek patlatma) reddedilmelidir.

### 11.5 Araçlar

Veri araçlarının hepsi (`catalog_*` hariç) zorunlu `project` alanı alır; değeri proje kimliği ya da (izin varsa) `"portfolio"`dur. Bütün araçların `inputSchema` ve `outputSchema`'sı vardır. Yapısal içerik (`structuredContent`) ve aynı JSON'un metin hali birlikte döner. Ek açıklamalar (annotations) gerçek davranışı yansıtır. ChatGPT `readOnlyHint` olmayan aracı yazma sayar; okuma araçlarında bu ipucu zorunludur.

| Araç | Kapsam | Ek açıklamalar | Ne yapar |
|---|---|---|---|
| `mia_overview` | read | readOnly | Kurulum özeti (portföy): uygulamalar, bağlı kaynaklar, akış tazelikleri, hata ve token sonu uyarıları, bekleyen öneri sayısı, MIA sürümü |
| `projects_list` | read | readOnly | Projeler: ad, takma adlar, uygulamalar, bağlı kaynak özeti |
| `project_resolve` | read | readOnly | Serbest metinden projeyi bulur ("twitter video indir" → Twitter Video Downloader). Ad, takma ad, bundle/paket adı ve repo adı üzerinde bulanık eşleşme; belirsizse adaylar ve güven bilgisi döner, tahmin yapmaz |
| `project_overview` | read | readOnly | Projenin uygulamaları, atanmış kaynakları ve tazelikleri, kampanya sayıları, repolar, bekleyen öneriler, uyarılar |
| `catalog_list` | read | readOnly | Tablo ve görünüm listesi: katman, açıklama, taneciklik, kaynaklar, tazelik (filtrelenebilir) |
| `catalog_describe` | read | readOnly | Kolonlar (tip, açıklama, birim, kaynak alan), anahtarlar, örnek birleştirmeler, uyarılar, örnek satırlar |
| `sql_query` | read | readOnly | Sandbox'ta SQL; `params`, `max_rows`, `as_of`; sonuç + köken + `query_id` |
| `sql_page` | read | readOnly | `query_id` ile sonraki sayfa |
| `sync_status` | read | readOnly | Kaynak veya akış bazında son çekimler, imleçler, hatalar, boşluklar, geçmiş veri çekimi ilerlemesi |
| `entity_history` | read | readOnly | Bir reklam varlığının alan değişim tarihçesi (`hist.ad_entity_changes`) |
| `live_entity_get` | read | readOnly, openWorld | Kaynak API'den güncel varlık durumu: kampanya, set, reklam, keyword. Sonuç `hist`e de işlenir. |
| `source_query_ga4` | read | readOnly, openWorld | GA4 runReport veya runFunnelReport tanımı çalıştırır (kota bütçeli); sonuç `core.ga4_report_rows`e yazılır; isteğe bağlı olarak takvime eklenir |
| `repo_list` | read | readOnly | Projeye bağlı repolar, son senkron, varsayılan dal |
| `repo_tree` | read | readOnly | Dizin ağacı (yol filtreli, derinlik sınırlı) |
| `repo_search` | read | readOnly | ripgrep: regex, glob, bağlam satırları; sonuç sınırlı |
| `repo_read` | read | readOnly | Dosya okuma (satır aralığı; boyut sınırı; ikili dosya reddi) |
| `repo_log` | read | readOnly | Commit geçmişi (yol filtreli). Örnek: "paywall ne zaman değişti" |
| `actions_capabilities` | read | readOnly | Platform × işlem türü: etkin mi, koruma sınırları, platform kısıtları (Meta saatte 4 bütçe değişikliği, App kampanyası strateji kilidi…) |
| `actions_list` / `actions_get` | read | readOnly | Öneriler ve durumları, yürütme sonuçları, denetim kaydı |
| `sync_request` | propose | idempotent | Akış veya pencere için öncelikli yeniden çekim (MIA içi; reklam hesabına yazmaz) |
| `actions_propose` | propose | destructive: false (onaysız etkisi yok), openWorld | Bir veya birden çok yazma işlemini öneri olarak kaydeder. Döner: `proposal_id`, doğrulama sonucu, önce/sonra farkı, koruma sınırı kontrolleri, panel bağlantısı |
| `actions_cancel` | propose | idempotent | Bekleyen öneriyi iptal eder |

**Bilinçli olarak olmayan araç:** `actions_approve` / `actions_execute`. Onay yalnızca panelde verilir (U-02).

### 11.6 Prompt'lar ve kaynaklar

- **Kaynaklar (resources):**
  - `mia://catalog` (katalog özeti, Markdown)
  - `mia://caveats` (bütün kaynak uyarıları)
  - `mia://projects/{project_id}` (proje kartı: uygulamalar, kimlikler, atanmış kaynaklar, repolar)
- **Prompt'lar (isteğe bağlı başlangıç şablonları; D-11):** `growth_review`, `adset_triage`, `funnel_investigation`, `country_expansion`, `keyword_opportunities`, `attribution_health`. Her prompt ajana **yöntem** verir: hangi tablolara bakılacağı, hangi uyarıların kontrol edileceği, kod incelemesinin ne zaman yapılacağı, öneri oluşturmadan önce canlı durumun okunması. **Formül, eşik ve hazır karar içermez** (§3.3). `instructions:lint` bunları da denetler.

### 11.7 Denetim ve gözlem

- Her MCP çağrısı `state.sqlite` → `mcp_calls` tablosuna yazılır: zaman, token kimliği, araç, argüman özeti (SQL tam metni dahil), süre, satır sayısı, hata. Sır içeren alan yoktur.
- Panelde "MCP" sekmesinde son çağrılar görünür. Kullanıcı ajanın ne sorduğunu izleyebilir.

---

## 12. Yazma işlemleri ve onay motoru

### 12.1 Akış

```
Ajan: actions_propose (project = P, idempotency_key)
  → MIA: varlık P projesine atanmış mı? Değilse → reddet (U-09)
  → MIA: canlı durumu okur (live_get)
  → platform kısıt doğrulaması + koruma sınırları
  → öneri kaydı: status = pending_approval
      (payload, önce/sonra farkı, gerekçe, kanıt sorguları ve sonuç anlık görüntüsü, ters işlem)
Panel: kullanıcı inceler → işlem bazında onay veya red
  (öneri gerekçesi DÜZ METİN, platformdan okunan önce/sonra farkının ALTINDA gösterilir; S-08)
  (yüksek riskli işlemlerde şifre veya TOTP ile yeniden doğrulama)
  → onay tek kullanımlık tüketilir; payload özeti (digest) onaya bağlıdır
  → MIA: koruma sınırları, yazma ana anahtarı ve proje ataması YENİDEN kontrol edilir;
         hesap limiti, bekleyen ve sonucu bilinmeyen işlemler dahil REZERVE edilir
  → MIA: canlı durumu YENİDEN okur (yalnızca işlemin dokunduğu alanlar + durum)
      → öneri anından beri değişmişse → status = stale (yürütülmez)
  → kalıcı gönderim niyeti yazılır (dispatch intent) → varlık başına kilit (aynı varlığa eşzamanlı işlem yok)
  → yürütme (connector.apply; sağlayıcı destekliyorsa idempotency anahtarıyla)
      → yanıt kaybolur / zaman aşımı / çökme → status = unknown → UZLAŞTIRMA (canlı okuma);
        sonuç netleşmeden yeniden deneme YOK
  → geri okuma (read_back) → beklenen değerle karşılaştırma → status = applied | failed | partially_applied (işlem bazında sonuç)
  → hist.ad_entity_changes (observed_by = mia_action:<id>) + denetim kaydı
  → ilgili akışlar için hedefli yeniden çekim
```

- **Öneri ömrü:** Varsayılan 24 saat; sonra `expired`.
- **Toplu öneri:** Ajan bir "plan" içinde birden çok işlem önerebilir. Panelde her işlem ayrı onaylanır veya reddedilir. "Tümünü onayla" yalnızca koruma sınırlarının altında kalan ve yeniden doğrulama gerektirmeyen işlemler için, en fazla 10 işlemlik ve liste açılıp görüldükten sonra kullanılabilir; her işlem için ayrı onay kaydı üretir.
- **Durum makinesi:** `pending_approval → approved → dispatching → applied | failed | partially_applied | unknown → reconciled_* | stale | expired | rejected | manual_required`. `unknown` durumundaki işlem uzlaştırılmadan aynı varlığa yeni işlem gönderilmez.
- **Elle uygulama yedeği (`manual_required`):** Platform API'si işlemi reddederse (ör. Meta'nın API'den güncellemeyi kapattığı eski Advantage+ kampanyaları, §10.11), öneri "platform arayüzünde elle uygula" adımına döner: panel değişikliği ve doğrudan bağlantıyı gösterir, kullanıcı uygular, MIA geri okuyarak doğrular ve denetime yazar.
- **Geri alma:** Her uygulanmış işlem için ters işlem (`inverse()`) saklanır. Panelde "geri al" yeni bir öneri oluşturur ve aynı onay akışından geçer.

### 12.2 v1 işlem kataloğu

| İşlem | Google Ads | Meta | Apple Ads | TikTok |
|---|---|---|---|---|
| `set_status` (durdur/başlat) | Kampanya, ad group (App: SP-09), reklam | Kampanya, set, reklam | Kampanya, ad group, keyword | Kampanya, set, reklam |
| `set_daily_budget` | Kampanya bütçesi | Kampanya (Advantage bütçesi) veya set | Kampanya `dailyBudget` | Kampanya veya set (CBO'ya göre) |
| `set_bid_target` | tCPA/tROAS değeri (strateji türü değişmez) | `bid_amount`, `roas_average_floor` (mevcut strateji türünde) | Ad group `bid` (MANUAL_CPT), keyword `bid` | `bid_price`, `conversion_bid_price`, `deep_cpa_bid`, `roas_bid` |
| `keywords_add` / `negative_keywords_add` / keyword durum ve teklif | — | — | ✓ | — |
| `targeting_countries` (ekle/çıkar) | Kampanya konum kriteri | Set `geo_locations.countries` | Kampanya `countryOrRegion` | Set `location_ids` |

Bu tablo dışındaki her işlem reddedilir: kampanya oluşturma, kreatif, strateji türü değişikliği, hedef kitle.

### 12.3 Koruma sınırları (S-05)

Kullanıcı panelde ayarlar; varsayılanlar güvenli tarafta. Koruma sınırları güvenlik kuralıdır, iş metriği değildir; U-01 ile çelişmez.

| Sınır | Varsayılan |
|---|---|
| Yazma ana anahtarı (kill switch) | **Kapalı.** Kullanıcı açıkça etkinleştirir. |
| Platform başına ve işlem türü başına etkinlik | Hepsi kapalı; tek tek açılır |
| Tek işlemde bütçe artışı | En fazla %30 |
| Tek işlemde bütçe azalışı | En fazla %50 |
| Varlık başına mutlak günlük bütçe tavanı | Kullanıcı girmeden bütçe artışı önerilemez |
| Hesap başına günlük toplam bütçe artışı | Kullanıcı tanımlar |
| Teklif ve hedef değişikliği | Tek işlemde en fazla %25 |
| Ülke ekleme | Tek işlemde en fazla 5 ülke |
| Keyword ekleme | Tek işlemde en fazla 50 |
| Günlük uygulanan işlem sayısı | 50 |
| Durdurulmuş varlığı başlatma | Bütçe artışı gibi sayılır: başlatılan varlığın günlük bütçesi hesap günlük artış sınırına dahil edilir |
| Yeniden doğrulama gerektiren işlemler | Bütçe artışı, ülke ekleme, durdurulmuş kampanyayı başlatma |
| Bütçe anlamı | Panel, platformun bütçe anlamını açıkça yazar (ör. Google'da "ortalama günlük bütçe"; günlük harcama bunun 2 katına çıkabilir). Geri almanın harcanmış parayı ve öğrenme durumunu geri getirmediği her öneride yazılıdır. |
| Platform kısıtları (sabit) | Meta: set başına saatte en fazla 4 bütçe değişikliği; Google App: strateji türü kilidi; TikTok CBO kısıtı; Apple Ads `MAX_CONVERSIONS` uyarısı |

### 12.4 Güvenlik özellikleri

- **Yürütücü izolasyonu:** `mia/actions/executor.py` yalnızca `ApprovalService.execute(approval_id)` tarafından çağrılabilir. Onay kaydı, panel oturumunun kimliği ve onay anının HMAC imzasını taşır. `writes:guard` kapısı statik olarak başka çağıranı yasaklar.
- **Yazma kimliği ayrımı** (D-13): Yazma kapsamlı kimlik bilgisi, kullanıcı "yazmayı etkinleştir" adımını tamamlayana kadar istenmez ve saklanmaz.
- **Bayatlık koruması:** Onaydan sonra, işlemin dokunduğu alanlar veya durum öneri anındakinden farklıysa işlem yapılmaz. Platform otomasyonunun değiştirdiği ilgisiz alanlar bayatlık sayılmaz.
- **Kurtarma testleri:** Gönderimden önce, uzak uygulamadan sonra ve yerel onaydan önce çökme senaryoları `writes:recovery` testinde kanıtlanır; aynı işlem iki kez uygulanamaz.
- **Denetim:** Her öneri ve sonuç değişmez kayıt olarak tutulur. Silinemez; yalnızca saklama süresiyle arşivlenir.

---

## 13. GitHub entegrasyonu

- **Bağlantı:** Fine-grained PAT (Contents: read, Metadata: read). Tek sahip veya organizasyon kapsamlıdır; birden fazla organizasyon için birden fazla token eklenebilir. Süre sonu panelde gösterilir.
- **GitHub App** (daha uzun ömürlü ve çok organizasyonlu kullanım için): Ertelenmiş karar.
- **Proje → repo ataması:** Bir projeye birden fazla repo bağlanabilir (uygulama, backend, ortak paket). Monorepo için alt yol (`paths`) tanımlanır.
- **Senkron:** `git clone --depth 1 --filter=blob:none` ile sığ kopya `/data/repos` altına alınır. Saatlik `fetch`, ya da `sync_request` ile anında. `repo_log` için geçmiş derinliği isteğe bağlı artırılabilir (varsayılan 500 commit).
- **Okuma araçları:** §11.5. Arama ripgrep ile yapılır; GitHub code search API kullanılmaz (dakikada 10 istek, yalnızca varsayılan dal, 384 KB dosya sınırı).
- **Güvenlik (S-04):**
  - Yalnızca kayıtlı repolar okunur. Yol normalizasyonu ve `..`/symlink kaçışı engellenir.
  - `.env`, anahtar ve sertifika dosyaları için okuma reddi listesi uygulanır (kullanıcı genişletebilir).
  - Kod MCP dışında hiçbir yere gönderilmez.
  - MIA repoya **yazmaz**: commit, PR veya issue açmaz. Kod değişikliği önerisi ajanın kendi işidir.

---

## 14. Panel

### 14.1 İlkeler

- Panel bir **kurulum ve kontrol** yüzeyidir; analiz yüzeyi değildir. İş metriği grafiği yoktur (U-01). Yalnızca operasyonel görseller vardır: tazelik, satır sayısı, depolama, kota.
- Tek kullanıcı. Oturum çerezi `HttpOnly`, `Secure` (HTTPS'te), `SameSite=Strict`. İsteğe bağlı TOTP.
- Erişilebilir (WCAG 2.2 AA), klavye ile kullanılabilir, açık/koyu tema.

### 14.2 Kurulum sihirbazı (ilk açılış)

1. **Hoş geldin:** MIA'nın ne yaptığı ve ne yapmadığı, 3 madde.
2. **Yönetici şifresi** (+ isteğe bağlı TOTP).
3. **Ana anahtar:** İlk açılışta `/run/secrets/mia_master_key` yoksa üretilir. "Bu anahtarı yedekle; kaybedersen kimlik bilgilerini yeniden girmen gerekir" uyarısı ve tek seferlik indirme.
4. **Mod seçimi:** "Demo verisiyle dene" veya "Kaynak bağla".
5. **İlk proje:** Ad ve takma adlar → uygulamalar (iOS/Android).
6. **Projenin kaynakları:** Kategori sırasıyla gelir → store → reklam → analitik → reklam geliri → MMP. Proje düzeyi kaynakta anahtar girilir; hesap düzeyi kaynakta bağlantı kurulur (ya da mevcut bağlantı seçilir) ve bu projeye ait parça işaretlenir. Her kart: resmî konsola giden adım adım rehber (yalnızca kimlik bilgisi kurulumu; atıf tarifi değil), form, test, keşif.
7. **GitHub:** Projenin reposunu bağla (atlanabilir).
   Sonraki projeler aynı akışla Projects sayfasından eklenir; hesap düzeyi bağlantılar tekrar sorulmaz.
8. **Ajanını bağla:** Token oluştur; Claude Code, Cursor, Codex ve Gemini CLI için kopyalanabilir komutlar. claude.ai ve ChatGPT için herkese açık URL ve OAuth rehberi.
9. **Bitti:** "Ajanına şunu sor: *What's connected in MIA and how fresh is the data?*"

### 14.3 Bilgi mimarisi

| Bölüm | İçerik |
|---|---|
| **Projects** (ana sayfa) | Proje kartları: uygulamalar, kaynak durumları (yeşil/sarı/kırmızı), bekleyen onaylar. Proje sayfası sekmeleri: **Sources** (projenin kaynakları ve atamaları), **Apps**, **Campaigns** (atanmış kampanyalar), **Repos**, **Actions** (projenin önerileri), **Data** (proje kapsamlı katalog ve SQL konsolu) |
| **Connections** | Hesap düzeyi bağlantılar ve hangi projelere atandıkları; kimlik bilgisi (gizli, yalnızca "değiştir"); akışlar (aç/kapat, takvim, düzeltme penceresi bilgisi); geçmiş veri çekimi ilerlemesi; son hatalar; token sona erme tarihleri |
| **Unassigned** | Hiçbir projeye atanamamış kampanyalar, store uygulamaları ve ad unit'ler; tek tıkla projeye atama |
| **Data** | Katalog gezgini, tablo önizleme, kolon sözlüğü, tazelik, `meta.gaps`; salt okunur SQL konsolu (MCP ile aynı sandbox) |
| **Actions** (bütün projeler) | Bekleyen öneriler, proje etiketiyle (gerekçe, kanıt, önce/sonra farkı, koruma sınırı sonuçları, onay/red), geçmiş, geri alma, koruma sınırı ayarları, yazma ana anahtarı |
| **MCP** | Uç nokta, token'lar (oluştur, iptal, kapsam), istemci yapılandırma parçaları, OAuth ayarları, son çağrılar |
| **Settings** | Herkese açık URL, yedekler, saklama, güvenlik (şifre, TOTP, anahtar döndürme), güncelleme kontrolü (varsayılan kapalı), loglar, "hakkında" |

---

## 15. Güvenlik

### 15.1 Tehdit modeli (özet)

| Tehdit | Önlem |
|---|---|
| Ajanın veya prompt injection'ın yetkisiz reklam değişikliği yapması | U-02: MCP'de onay aracı yok; panel onayı, bayatlık koruması, koruma sınırları |
| Ajanın SQL ile dosya sistemine veya sırlara erişmesi | S-02 sandbox; `state.sqlite` ayrı; dış erişim kapalı |
| Kaynak verisindeki kötü niyetli metin (yorum, kampanya adı) üzerinden prompt injection | Veri olarak işaretlenir; araç çıktılarında "untrusted data" alanı ayrı; talimatlarda uyarı |
| Kimlik bilgisi sızması (log, yedek, MCP) | S-01 zarf şifreleme, redaksiyon, U-08 |
| MCP uç noktasının internete kimliksiz açılması | S-03 |
| Repo üzerinden sır okunması | S-04 okuma reddi listesi |
| Panel oturum ele geçirme | S-06 |
| Kötü niyetli güncelleme veya bağımlılık | İmzalı imaj (cosign), SBOM, kilitli bağımlılıklar, Dependabot (yalnızca uyarı) |

### 15.2 Güvenlik değişmezleri

| # | Değişmez | Zorlama |
|---|---|---|
| S-01 | Bütün kimlik bilgileri `state.sqlite`'ta zarf şifrelemeyle (kayıt başına veri anahtarı, AES-256-GCM, ana anahtarla sarılı; `key_id` ile döndürülebilir) saklanır. Ana anahtar veriden ayrı bir dosyadadır (`0400`). Sırlar loglanmaz, MCP veya panelden geri okunmaz. | `secrets:test` (log redaksiyonu, API yanıt taraması) + gitleaks |
| S-02 | Ajan SQL'i §11.4 sandbox'ından başka yoldan çalıştırılamaz. | `sandbox:test` |
| S-03 | MCP ve panel her zaman kimlik doğrulaması ister. Panel varsayılan olarak `127.0.0.1`'e bağlanır. | `verify:smoke` + yapılandırma testi |
| S-04 | Repo okuma yalnızca kayıtlı repolarla ve yol kaçışına karşı korumalı yapılır; reddedilen dosya kalıpları okunmaz. | `repo:test` |
| S-05 | Yazma işlemleri koruma sınırlarından, bayatlık kontrolünden ve geri okumadan geçmeden "applied" sayılmaz. Yazma ana anahtarı varsayılan olarak kapalıdır. | `writes:guard` + senaryo testleri |
| S-06 | Panel şifresi argon2id ile saklanır. Oturumlar sunucu tarafında, süreli ve iptal edilebilir. Giriş denemeleri hız sınırlıdır. CSRF koruması vardır. | `panel:security` testleri |
| S-07 | Container root olmayan kullanıcıyla, salt okunur kök dosya sistemiyle (yalnızca `/data` ve `/tmp` yazılabilir) ve `no-new-privileges` ile çalışır. | Compose ve imaj testi |
| S-08 | Kaynak verisinden gelen serbest metin (yorum, kampanya adı, olay parametresi) **ve repo içeriği** (kod yorumları, README, dosya içerikleri) araç çıktısında "untrusted data" olarak işaretlenir. Talimatlar ajanı bu metinlerdeki komutlara uymaması için uyarır. Öneri gerekçesi panelde düz metin, platformdan okunan önce/sonra farkının altında ve ayrı görünür. | `mcp:conformance` (repo içerikli injection seti dahil) |
| S-10 | Kişisel ve kısıtlı veri: her kolonun `pii_class` ve `mcp_exposure` (`show` / tutarlı `hash` / `hide`) değeri vardır. Varsayılanlar: reklam kimlikleri (IDFA/GAID) ve doğrudan kimlikler `hash`; sözleşmesi ileri paylaşımı kısıtlayan alanlar (ör. Meta AMM satır düzeyi veri) M-12 sonuçlanana kadar `hide`. Token bazında tablo izin listesi ve "kullanıcı düzeyi tabloları kapat" anahtarı vardır. Hash tutarlıdır; ajan birleştirme yapabilir. | `isolation:test` + `secrets:test` genişletmesi |
| S-11 | Bütün ağ yolları envanterlidir: connector HTTP, gRPC (BigQuery Storage), git alt süreçleri, OAuth/CIMD meta veri çekimi, imzalı rapor indirme URL'leri. Her yönlendirme ve çözülen adres doğrulanır; özel ve link-local adresler engellenir; kimlik bilgisi farklı bir hosta yönlendirmede iletilmez. CIMD için ayrı, kısıtlı bir çekici kullanılır (SSRF). | `egress:test` + `ssrf:test` |
| S-09 | Uzak erişimde HTTPS zorunludur. Panel, HTTP üzerinden herkese açık bir URL'yi kabul etmez. | Yapılandırma doğrulaması |

### 15.3 Sırlar ve anahtarlar

- **Ana anahtar:** 32 bayt rastgele değer, `/run/secrets/mia_master_key` (Docker secret veya bind mount, `0400`). Ortam değişkeni yalnızca kullanıcı ısrar ederse ve uyarıyla kabul edilir.
- **Döndürme:** `mia rotate-key` yeni anahtarla bütün veri anahtarlarını yeniden sarar. Eski anahtar, eski yedekleri açabilmek için kullanıcının seçimiyle saklanır.
- **DuckDB şifrelemesi (isteğe bağlı, D-12):** `ATTACH … (ENCRYPTION_KEY …)` ile AES-256-GCM (dosya, WAL ve geçici dosyalar). Parquet lake dosyaları DuckDB tarafından şifrelenmez; disk şifrelemesi (LUKS/FileVault) önerilir. Not: DuckDB şifrelemesi henüz NIST uyumlu değildir.

---

## 16. Kurulum, işletim, yedek ve yükseltme

### 16.1 Dağıtım

- **İmaj:** `ghcr.io/bubiapps-ltd/mia:<semver>` (çok mimarili: amd64, arm64). Hedef boyut < 400 MB. Cosign imzası ve SBOM.
- **Compose dosyası** (repoda `deploy/compose.yaml`):
  - `mia` servisi; volume `mia-data:/data`; secret `mia_master_key`; port `127.0.0.1:8790:8790`; `read_only: true`, `tmpfs: /tmp`, `user: 10001`, `security_opt: no-new-privileges`.
  - Profil `public`: Caddy ile otomatik HTTPS (alan adı ortam değişkeninden).
- **Tek komutla kurulum:** `curl -fsSL https://getmia.download/install.sh | sh`
  - Docker'ı kontrol eder, `~/mia` klasörü açar, ana anahtarı üretir, compose dosyasını indirir, başlatır ve panel adresini yazar.
  - Betik okunabilir ve kısadır; repoda yaşar. Kurulum dokümanı "önce oku" diye bağlantı verir.
- **Asgari donanım:**
  - Derin mod olmadan: 2 vCPU, 2 GB RAM, 10 GB disk.
  - Derin modla: 4 vCPU, 8 GB RAM, olay hacmine göre disk (§8.9).
- **Desteklenen ortamlar:** Linux VPS, ev sunucusu, macOS (Docker Desktop/OrbStack), Windows (WSL2). Coolify, Railway ve Render şablonları ertelenmiş karardır.

### 16.2 Yedek ve geri yükleme

- **Tutarlılık sınırı:** Yedek, bir **yayın kuşağı** sınırında alınır: yazıcı kısa bir bariyerle yeni çekim yayımlamayı durdurur; `state.sqlite` (çevrimiçi yedek API'si), o kuşağın DuckDB dosyası ve o kuşağa kadar commit edilmiş lake manifestosu birlikte kaydedilir; yedek sırasında manifestteki lake dosyaları silinmeye karşı sabitlenir.
- **Otomatik:** Günlük yerel yedek (`/data/backups`, saklama sayısı varsayılan 7). Bu yerel yedek "meta veri kurtarma"dır (aynı diskte). **Tam kurtarma** için lake de yedeklenmelidir: `mia backup` başka bir diske veya uzak hedefe (kullanıcının S3/B2/rsync hedefi) artımlı lake kopyası alır.
- **Elle:** `mia backup --out <dosya|hedef>`. Lake (Parquet) + `state.sqlite` + kuşak DuckDB + manuel atamalar ve model sürümü; ana anahtar **dahil edilmez** (ayrı saklanır).
- **Geri yükleme:** `mia restore <dosya>` → bütünlük kontrolü → DuckDB yoksa veya bozuksa lake'ten yeniden kurulum (`mia rebuild-warehouse`).
- **Kural:** Ham veri (lake) gerçeğin kaynağıdır; DuckDB her zaman yeniden kurulabilir (U-04, T-04).

### 16.3 Yükseltme

- Yeni imaj → açılışta sürüm kontrolü → otomatik ön yedek (`state.sqlite` + DuckDB) → migration'lar → warehouse modellerinde değişiklik varsa ilgili tabloların yeniden kurulumu (arka planda; eski tablolar hazır olana kadar hizmet verir).
- Migration başarısız olursa ön yedek geri yüklenir ve önceki imaj sürümüne dönüş talimatı loglanır.
- **Sürüm politikası:** SemVer. Ham lake biçimi sürümlüdür (`lake_format_version`); büyük sürümlerde dönüştürücü sağlanır.

### 16.4 Teşhis

`mia doctor` şunları kontrol eder ve paylaşılabilir, sırları redakte edilmiş bir rapor üretir: disk, bellek, saat senkronu, ana anahtar erişimi, DuckDB bütünlüğü, kaynak durumları, açık port ve bağlama adresi.

---

## 17. Performans ve kaynak hedefleri (NFR)

| Hedef | Değer | Ölçüm |
|---|---|---|
| Container açılışı → panel hazır | < 10 sn (boş), < 30 sn (100 GB lake) | `verify:smoke` + perf testi |
| Demo modu → ilk MCP cevabı | < 5 dk (J-01) | Senaryo testi |
| `sql_query` p95 (core tabloları, 20 uygulama, 2 yıl reklam ve gelir verisi) | < 1,5 sn | `perf:bench` (sentetik veri) |
| `sql_query` p95 (derin mod, huni biçimli sorgu: kullanıcı × zaman sıralı, eşzamanlı ingestion altında) | Hedef SP-12 ölçümüyle belirlenir; başlangıç hedefi 100M olay / 30 gün aralık için < 15 sn (4 vCPU / 8 GB) | `perf:bench` + SP-12 |
| Günlük artımlı senkron (20 uygulama, bütün kaynaklar) | < 30 dk | `perf:bench` |
| Boşta bellek | < 300 MB | `perf:bench` |
| Ajan sorgu payı | Query worker ayrı süreç: varsayılan RAM'in %40'ı, çekirdeklerin yarısı, en fazla 2 eşzamanlı sorgu; worker OOM'u ingestion'ı durdurmaz | Yük testi + SP-01 |
| Panel ilk yükleme | < 300 KB JS (gzip), LCP < 1,5 sn (yerel) | Lighthouse CI (elle) |
| İmaj boyutu | < 400 MB | `image:size` |

---

## 18. Teknoloji yığını, repo yapısı, kritik yollar

### 18.1 Yığın (D-05)

| Katman | Seçim | Gerekçe |
|---|---|---|
| Dil (arka uç) | Python 3.13, `uv` | Veri ekosistemi; Google, Meta ve Apple API örnekleri; Arrow/DuckDB/Parquet birinci sınıf; resmî MCP Python SDK |
| Web | FastAPI + Uvicorn | ASGI; MCP SDK'sı aynı uygulamaya mount edilir |
| MCP | `mcp` 2.x (`MCPServer`, streamable HTTP) | Resmî SDK; 2026-07-28 + 2025-11-25 |
| Analitik | DuckDB 2.0.0 (ADR ile kilitli; yama sürümü testlerden sonra), PyArrow | §8.1 |
| Durum | SQLite (WAL) + SQLAlchemy Core + Alembic | Küçük ve sağlam; migration |
| HTTP | `httpx` (async) | Tek tip istemci; izin listesi sarmalayıcısı (U-05). Resmî SDK'lar yalnızca protokol gerektirirse: BigQuery Storage Read API (`google-cloud-bigquery-storage`). |
| Şifreleme | `cryptography` (AESGCM), `argon2-cffi` | S-01, S-06 |
| Zamanlayıcı | Süreç içi asyncio + `state.sqlite` iş tablosu | Ek servis yok (U-06) |
| Panel | React 19 + Vite + TypeScript (strict) + Tailwind + shadcn/ui + TanStack Router/Query | Statik derleme; FastAPI servis eder |
| Panel ↔ API | OpenAPI → üretilmiş TypeScript istemcisi | Tip güvenliği |
| Test | pytest, pytest-asyncio, hypothesis (normalize modeller), Playwright (panel E2E), MCP SDK istemcisi (uçtan uca araç testleri) | §19 |
| Lint ve format | ruff, mypy (strict), import-linter (T-07); eslint, prettier, tsc | |
| Paketleme | Çok aşamalı Dockerfile (panel derleme → Python wheel → distroless benzeri çalışma imajı); buildx çok mimari | < 400 MB |
| Doküman sitesi | Astro Starlight (getmia.dev) | Statik; repoda `site/` |

### 18.2 Repo yapısı

```
mia/
├── AGENTS.md · CLAUDE.md · TODO.md · RUNLOG.md · ARCHITECTURE.md      # blueprint-system iskeleti
├── README.md · LICENSE (AGPL-3.0) · SECURITY.md · CONTRIBUTING.md · CODE_OF_CONDUCT.md
├── backend/
│   ├── pyproject.toml · uv.lock
│   ├── mia/
│   │   ├── app.py                 # FastAPI kurulumu, lifespan, mount'lar
│   │   ├── config.py
│   │   ├── cli.py                 # mia init|backup|restore|rotate-key|doctor|demo|rebuild-warehouse|compact
│   │   ├── vault/                 # S-01
│   │   ├── scheduler/
│   │   ├── lake/                  # Parquet yazıcı, manifest, saklama
│   │   ├── warehouse/             # Model çalıştırıcı, as-of, katalog yükleyici
│   │   ├── connectors/
│   │   │   ├── base/              # Sözleşme, http sarmalayıcı, rate limit, pencere bölme
│   │   │   ├── revenuecat/ adapty/ superwall/ appstoreconnect/ googleplay/
│   │   │   ├── ga4/ bigquery_bridge/ googleads/ meta/ appleads/ tiktok/
│   │   │   ├── admob/ applovin_max/ appsflyer/ adjust/ tenjin/ ecb_fx/
│   │   ├── mcp/                   # MCPServer, araçlar, sandbox, instructions.md, prompts/
│   │   ├── actions/               # Öneri, doğrulama, koruma sınırları, onay, executor, denetim
│   │   ├── repos/                 # Git senkron, ripgrep, yol koruması
│   │   ├── panel_api/             # Panel REST uç noktaları
│   │   ├── oauth/                 # P10: yetkilendirme sunucusu
│   │   └── demo/                  # Sentetik veri üreticisi
│   └── tests/ (unit · contract · golden · scenario · sandbox · perf)
├── warehouse/
│   ├── sql/<layer>/<model>.sql    # core, hist, link modelleri
│   └── catalog/<table>.yaml       # Veri sözlüğü
├── panel/                         # React SPA
├── deploy/ (Dockerfile · compose.yaml · Caddyfile · install.sh)
├── site/                          # getmia.dev (Astro Starlight)
├── docs/                          # blueprint-system docs ağacı (İngilizce)
└── infra/scripts/                 # Kapılar: next_task.py, doc_budget.py, ci_guard.py, metrics_guard.py…
```

### 18.3 Kritik yollar

Hatası pahalı veya geri alınamaz alanlar. Her biri bir `.claude/rules/<alan>.md` dosyası ve ek kapı alır.

| Kritik yol | Dosya yolları | Ek kapı |
|---|---|---|
| Yazma ve onay motoru | `backend/mia/actions/**`, `backend/mia/connectors/*/writes.py` | `writes:guard`, yazma senaryo testleri |
| Sorgu sandbox'ı | `backend/mia/mcp/sandbox/**` | `sandbox:test` |
| Sırlar | `backend/mia/vault/**` | `secrets:test` |
| Lake ve migration'lar | `backend/mia/lake/**`, `backend/migrations/**`, `warehouse/sql/**` | `warehouse:rebuild`, `migrations:test`, `metrics:guard` |
| MCP sözleşmesi | `backend/mia/mcp/**` | `mcp:conformance`, `instructions:lint` |
| Repo okuma | `backend/mia/repos/**` | `repo:test` |
| OAuth | `backend/mia/oauth/**` | `oauth:test` (spec uyumu) |

### 18.4 Kod kuralları (özet; ayrıntı `docs/development/conventions.md`)

- Her şey İngilizce (U-07). Docstring yalnızca gerektiğinde; kodu tekrarlayan yorum yok.
- Connector'lar yalnızca `connectors/base` arayüzlerini kullanır. Doğrudan `httpx.AsyncClient()` açılmaz (T-07).
- Para `Decimal`/`DECIMAL`, zaman `datetime` (tz-aware). `float` para için yasak.
- Warehouse SQL: CTE'li, tek model tek dosya, başlıkta `-- grain:` ve `-- keys:` yorumu (`catalog:check` okur).
- Panel: shadcn bileşenleri; tema token'ları; ham renk ve boşluk değeri yok.

### 18.5 Ortamlar

- **Geliştirme:** `make dev`. Arka uç `uvicorn --reload`, panel `vite`, demo verisi. Kimlik bilgisi gerekmez.
- **Canlı kontrol:** Geliştiricinin kendi kimlik bilgileriyle `mia dev live-check` (yerel, elle).
- **Pilot (P11):** BubiApps'in kendi sunucusunda gerçek kurulum (M-04).

### 18.6 CI/CD

- Yalnızca self-hosted runner: `runs-on: [self-hosted, linux, mia-ci]`. Tetikleyici yalnızca `workflow_dispatch` (blueprint-system v3 K3). Runner'ın yeri M-03'te belirlenir.
- **Repo herkese açıldığında güvenlik notu:** GitHub, herkese açık repolarda self-hosted runner'ı fork PR'larından gelen kodla çalıştırmanın riskli olduğunu belirtir. Bu yüzden PR/push tetikleyicisi **hiçbir zaman** eklenmez, `workflow_dispatch` yalnızca bakımcılar tarafından çalıştırılır ve runner izole bir VM'de durur (D-16).
- **Sürüm:** `v*` etiketi → bakımcının elle tetiklediği `release` iş akışı → imaj derleme (buildx), cosign imzası, SBOM, GitHub Release notları.

---

## 19. Doğrulama stratejisi ve kapılar

### 19.1 Katmanlar (blueprint-system v3)

| Katman | Ne | Ne zaman |
|---|---|---|
| K1 | İşe dar testler: ilgili unit, contract ve golden testleri; değiştiyse docs | Her iş |
| K2 | Tam kapı seti + `verify:smoke` (container'ı demo modunda başlat; panel sağlık kontrolü; MCP istemcisiyle bütün okuma araçlarını çağır; bir öneri oluştur, panel API'siyle onayla, sahte connector'la yürüt ve geri oku) | Faz sonu; **merge kapısı** |
| K3 | Self-hosted CI, elle tetiklenen | İstenirse |
| K4 | İnsan gözü: pilot kabulü (P11), panel kullanılabilirliği | Belirtilen fazlarda |

### 19.2 Senaryo kayıt defteri

| Senaryo | Yolculuk | Kapı olduğu faz |
|---|---|---|
| `scn_install_demo` | J-01 | P3 |
| `scn_connect_source_fixture` (her connector için fikstür sunucusuyla) | J-02 | P4 |
| `scn_app_registry_mapping` | J-03 | P2 |
| `scn_project_isolation` | J-12 | P3 (sorgu), P9 (yazma) |
| `scn_agent_troas_data_path` (MCP istemcisi demo verisinde Q-01 için gereken tabloları bulur, sorgular ve köken alır) | J-04 | P7 |
| `scn_propose_approve_execute` (sahte reklam API'si; bayatlık, koruma sınırı, geri okuma, geri alma) | J-05 | P9 |
| `scn_funnel_with_repo` (GA4 fikstürü + repo fikstürü) | J-06 | P8 |
| `scn_expired_credential_recovery` | J-09 | P4 |
| `scn_backup_restore_upgrade` (orijinal volume yok edildikten sonra geri yükleme; ingestion adımları arasında çökme) | J-10 | P10 (P11'den önce) |
| `scn_as_of_query` | J-11 | P7 |
| `scn_oauth_remote_client` (salt okunur token'la yazma araçlarına erişilemiyor) | — | P10 |
| `eval_agent_pack` (sabit bir ajan Q-01…Q-08 sorularını MCP üzerinden demo verisinde cevaplar; harici değerlendirici sayıları bilinen doğrularla karşılaştırır; desteklenmeyen sorularda beklenen ret) | J-04, J-06, J-07 | P11 |

### 19.3 Kapılar ve kanıtları

Her kapı oluşturulduğunda **bir kez** kasıtlı ihlalle kırmızı yandığı kanıtlanır (RUNLOG kaydı).

| Kapı | Neyi zorlar |
|---|---|
| `metrics:guard` | U-01: `warehouse/sql` ve `catalog` içinde yasak kolon adları (`roas`, `ltv`, `arpu`, `cpi`, `cpa`, `ctr`, `cvr`, `retention`, `churn`, `score`, `signal`, `forecast`, `predicted`…) ve kolonlar arası bölme/oran ifadeleri. İstisna: `vendor_computed` kaynak alanı, katalogda açıkça işaretli. |
| `writes:guard` | U-02/S-05: executor çağrı grafiği, MCP araç listesinde onay/yürütme aracı olmaması |
| `sandbox:test` | S-02 kötü niyetli sorgu seti |
| `secrets:test` | S-01: log redaksiyonu, API ve MCP yanıtlarında sır taraması; gitleaks |
| `egress:test` | U-05/S-11: demo modunda dışa bağlantı yok; connector, git, gRPC ve OAuth yollarında izin listesi dışı çağrı ve yönlendirme reddediliyor |
| `ssrf:test` | S-11: CIMD ve indirme URL'lerinde özel adres, yönlendirme ve DNS yeniden bağlama denemeleri reddediliyor |
| `erasure:test` | V-01 istisnası: silme sonrası lake, core, önbellek, kanıt ve logda kayıt kalmıyor; geri yükleme ve yeniden çekim sonrası geri gelmiyor |
| `replacement:test` | V-02: kaybolan satır, kesik sayfalama, sırasız indirme, boş kapsam, `as_of` |
| `writes:recovery` | §12.4 çökme ve belirsiz sonuç senaryoları; çift uygulama yok |
| `mcp:budget` | §11.4: büyük sorgu sonucu token bütçesinin altında; köken bilgisi her zaman yanıtın başında |
| `catalog:check` | Belgelenmemiş tablo veya kolon yok; `grain`/`keys` başlıkları tutarlı |
| `connector:contract` | §9.5 |
| `warehouse:rebuild` | Hamdan sıfırdan kurulum = artımlı kurulum (aynı sonuç) |
| `migrations:test` | Önceki sürümün fikstür verisinden yükseltme |
| `mcp:conformance` | Deterministik araç listesi, şemalar geçerli, ek açıklamalar doğru, kimliksiz istek 401, köken eki var |
| `instructions:lint` | `instructions.md` ve prompt'larda yasak kalıplar (eşik sayıları, "kapat/ölçekle" kararları, formüller) |
| `repo:test` | S-04 yol kaçışı, reddedilen dosyalar |
| `isolation:test` | U-09: proje kapsamlı sorgu başka projenin satırını döndürmez (fikstürde iki proje, ortak hesap bağlantısı); katalog nitelikli ad, sistem görünümü ve tablo fonksiyonuyla kaçış denemeleri reddedilir; `query_id` başka token/projeyle açılamaz; örnek satır, meta, kaynak ve hata mesajlarında sızıntı yok; başka projenin varlığına öneri reddedilir; proje kısıtlı token portföy isteyemez; yeniden atamadan sonra geçmiş satırlar yeni projeye taşınır |
| `lang:check` | U-07 |
| `image:size` | < 400 MB |
| `deps:check` | Kilit dosyaları, ADR'deki DuckDB sürümü, lisans uyumu (AGPL ile uyumsuz bağımlılık yok) |
| `docs:check`, `blueprint:check`, `invariants:check` | blueprint-system standart kapıları |
| `ci_guard.py` | Yalnızca self-hosted runner ve `workflow_dispatch` |

---

## 20. Açık kaynak yönetişimi, sürümleme, yayın

- **Görünürlük:** P0-P11 boyunca repo özel. P12 kabulünden sonra herkese açık (D-15).
- **Lisans:** AGPL-3.0-only. Her kaynak dosyada SPDX başlığı (`SPDX-License-Identifier: AGPL-3.0-only`).
- **Katkı:** CLA (CLA Assistant botu; imzasız PR merge edilmez). `CONTRIBUTING.md`: yeni connector rehberi (sözleşme, fikstür kaydı, kontrat testi, katalog dosyası), kod kuralları, PR şablonu.
- **Güvenlik politikası:** `SECURITY.md` ve GitHub private vulnerability reporting.
- **Sürümleme:** SemVer; `CHANGELOG.md` (Keep a Changelog). Connector'ların API sürüm geçişleri changelog'da ayrı başlık alır.
- **Destek kanalı:** GitHub Discussions (Q&A, Ideas, Show and tell). Issue şablonları: bug, connector request, docs.
- **Yol haritası:** GitHub Projects (herkese açık). Ertelenmiş kararlar (§23.2) yol haritası adayıdır.
- **Marka varlıkları:** Logo, renk ve tipografi P12'de. `site/` ve README aynı varlıkları kullanır.

---

## 21. getmia.dev ve lansman

### 21.1 Site

- **Teknoloji:** Astro Starlight; repoda `site/`; statik derleme. Barındırma: Cloudflare Pages veya GitHub Pages (M-02).
- **Landing yapısı:**
  1. Kahraman alanı: tek cümle + "self-hosted · open source · MCP" rozetleri + kurulum komutu
  2. Sorun: veriler 10 farklı panelde, ajan hiçbirini birlikte göremiyor
  3. Nasıl çalışır: §7.1 diyagramının sade hali
  4. Ajanınla konuş: gerçek bir Claude Code oturumunun kısa kaydı (demo verisi)
  5. Kaynak logoları (17 kaynak). Marka kullanım yönergelerine uyulur (M-08).
  6. Güvenlik: veriniz sizde, onaylı yazma, telemetri yok
  7. Kurulum (3 adım)
  8. GitHub yıldız butonu
- **Dokümantasyon:**
  - Kurulum (Docker, VPS, macOS, Windows)
  - Uzak erişim (Caddy, Cloudflare Tunnel, Tailscale)
  - Her kaynak için kimlik bilgisi rehberi (panel rehberinin genişletilmiş hali)
  - Ajan bağlama (her istemci)
  - Veri sözlüğü (katalogdan otomatik üretilir)
  - MCP araç referansı (şemalardan otomatik üretilir)
  - Yazma işlemleri ve koruma sınırları
  - Yedek ve yükseltme
  - Connector geliştirme
  - SSS: "Neden metrik hesaplamıyor?"
- **Analitik:** Sitede çerezsiz, gizlilik dostu bir sayaç kullanılabilir (ör. Plausible veya Cloudflare Web Analytics). Bu karar M-02'de verilir. **Ürün telemetrisi değildir** (U-05).

### 21.2 Lansman sırası (tarihsiz)

1. Pilot kabulü (P11) → repo herkese açık (P12)
2. Show HN, r/iOSProgramming, r/androiddev, r/FlutterDev, r/SideProject, Indie Hackers
3. MCP dizinleri: resmî MCP registry, Glama, PulseMCP, mcp.so, Smithery (yalnızca listeleme)
4. RevenueCat topluluğu, indie geliştirici bültenleri
5. BubiApps'in kendi deneyimini anlatan bir yazı: "MIA ile 12 uygulamanın büyüme verisini tek ajana açtık"

---

## 22. Değişmezler dizini

| ID | Kısa ad | Bölüm |
|---|---|---|
| U-01 | MIA hesaplama yapmaz | §6.3, §3.2 |
| U-02 | Onaysız yazma yok; MCP'de onay aracı yok | §6.3, §12 |
| U-03 | Her sonuç köken taşır | §6.3, §11.4 |
| U-04 | Ham veri değişmez; normalize katman yeniden kurulabilir | §6.3 |
| U-05 | Telemetri yok; dışa giden çağrılar izin listesinde | §6.3 |
| U-06 | Tek container, tek veri klasörü | §6.3 |
| U-07 | Repo içinde her şey İngilizce | §6.3 |
| U-08 | Sırlar geri gösterilmez | §6.3 |
| U-09 | Proje izolasyonu | §3.4, §6.3 |
| S-10, S-11 | Kişisel/kısıtlı veri gösterim politikası; ağ yolu envanteri ve SSRF | §15.2 |
| V-08 | Lake dosya sayısı sınırı | §8.3 |
| T-01…T-08 | Süreç modeli, idempotentlik, akış beyanı, determinizm, migration, sürüm kilidi, HTTP katmanı, API sürüm sabiti | §7.7 |
| V-01…V-08 | Append-only ham (silme istisnasıyla), değiştirme kuralları + köken, zaman, para, uyarılar, kısa saklamalı kaynaklar, deterministik eşleştirme | §8.3 |
| S-01…S-09 | Sırlar, sandbox, kimlik doğrulama, repo, yazma koruması, panel, container, güvenilmeyen metin, HTTPS | §15.2 |

---

## 23. Kararlar (ADR tohumları) ve ertelenmiş kararlar

### 23.1 Kararlar

| # | Karar | Gerekçe | Alternatif (reddedildi) |
|---|---|---|---|
| D-01 | Ürün adı MIA (Mobile Intelligence Agent); bir ulusal istihbarat servisinin baş harfleri kullanılmaz | 50 U.S.C. §3513, marka tescili, OAuth/App Review taklit riski, "verin sende" güven mesajıyla çelişki, aranabilirlik | Daha önceki üç harfli bir çalışma adı, AppSigint, AppDossier |
| D-02 | MIA hesaplama yapmaz; veri ambarı ve giriş-çıkış noktasıdır | Ürün sahibi kararı; tutarlılık ajanda; kapsam küçük kalır; ajanlar geliştikçe ürün eskimez | Metrik + sinyal katmanı, LTV projeksiyonu |
| D-03 | Depolama: DuckDB + hive Parquet lake + SQLite | §8.1 | Postgres, ClickHouse, NoSQL, BigQuery zorunlu, DuckLake (v1) |
| D-04 | Süreç içi zamanlayıcı; dış kuyruk yok | U-06 | Celery/Redis, Temporal |
| D-05 | Python arka uç + React panel, tek imaj | §18.1 | Tamamen TypeScript (Google Ads ve BigQuery Storage için resmî kütüphane eksikliği), Go (veri ekosistemi zayıf) |
| D-06 | Tek kullanıcı; rol ve çok kiracılık yok | Ürün sahibi kararı | Tek ekip çok üye, ajans çalışma alanları |
| D-07 | Sohbet yalnızca MCP üzerinden; panelde LLM yok | Ürün sahibi kararı | Panelde BYO-key sohbet |
| D-08 | Firebase: GA4 Data API (standart) + isteğe bağlı BigQuery köprüsü (derin); SDK yok | Ürün sahibi kararı; BigQuery'siz kullanım | Zorunlu BigQuery, MIA SDK'sı |
| D-09 | Atıf kurulum tarifi yok; ajan repoyu ve güncel kaynakları inceleyerek önerir | Ürün sahibi kararı; tarifler çabuk eskir | Resmî kod tarifleri, küçük paketler |
| D-10 | Kaynağın kendi hesapladığı değerler `vendor_computed` etiketiyle ham sunulur | Kaynak verisi saklanır ama MIA hesabı sayılmaz | Hiç almamak |
| D-11 | MCP prompt'ları isteğe bağlı yöntem şablonlarıdır; formül ve eşik içermez | Kullanıcının hızlı başlangıcı; U-01 ile uyumlu | Hiç prompt yok |
| D-12 | DuckDB şifrelemesi isteğe bağlı; disk şifrelemesi önerilir | Parquet şifrelenmez; performans | Zorunlu şifreleme |
| D-13 | Okuma ve yazma kimlikleri ayrı; yazma kapsamı yalnızca etkinleştirilince istenir | En az yetki | Tek kimlik |
| D-14 | Apple Ads için yalnızca Platform API 1.0 | v5 2027-01-26'da kapanıyor | v5 + geçiş |
| D-15 | Önce özel repo; pilot kabulünden sonra herkese açık | Güçlü ilk izlenim | İlk commit'ten açık |
| D-16 | CI yalnızca self-hosted, yalnızca `workflow_dispatch`; açık repoda PR tetikleyicisi asla yok | Kullanıcının makine kuralları; fork PR güvenliği | GitHub-hosted runner |
| D-17 | Lisans AGPL-3.0-only + **CLA** (çift lisans hakkı BubiApps'te) | Kapalı SaaS'a karşı koruma; ileride ücretli hosted/kurumsal sürüm kapısı açık | MIT, Apache-2.0; DCO (ticari lisansı imkânsız kılar) |
| D-18 | MCP kimlik doğrulaması: bearer (P3) + OAuth 2.1 / CIMD (P10) | Yerel istemciler hemen; claude.ai ve ChatGPT sonra | Yalnızca bearer |
| D-19 | Repo okuma için yerel sığ kopya + ripgrep; GitHub code search kullanılmaz | Hız sınırı, dal ve dosya boyutu kısıtları | Code search API |
| D-20 | Bildirim yok | Ürün sahibi kararı | Telegram/e-posta uyarıları |
| D-21 | Ana birim proje; bağlantılar hesap ya da proje düzeyinde, projeler atamalarla parça seçer; MCP ve yazma proje kapsamlı | Kullanıcı ürünleriyle düşünür; hesap düzeyi anahtarları tekrar girmek kotayı ve kullanıcıyı yorar | Kurulum düzeyinde ortak kaynaklar (izolasyon yok); her proje için her kaynağın ayrı kimlik bilgisi |
| D-22 | Yazıcı süreç + ayrı query worker süreci + salt okunur yayın kuşakları (tek container) | DuckDB ayarları global; ajan sorguları ingestion'ı boğmamalı ve sandbox ayarları yazıcıyı kısıtlamamalı; kuşaklar yedek tutarlılığı ve `as_of` için de sınır sağlar | Tek süreç + bağlantı havuzu (uygulanamaz), Quack ile istemci/sunucu (SP-01 yedeği) |
| D-23 | Gizlilik vaadi "MIA veriyi kimseye göndermez; ajanın LLM sağlayıcısına ne gideceğini kullanıcı seçer" olarak dürüstleştirildi; alan bazında `mcp_exposure`; silme istisnası | Bulut ajan sorgu sonuçlarını görür; platform şartları ileri paylaşımı kısıtlayabilir | "Hiçbir veri üçüncü tarafa gitmez" (yanlış olurdu); kısıtlı veriyi MIA'da toplayıp özet sunmak (U-01'e aykırı) |

### 23.2 Ertelenmiş kararlar ve tetikleyicileri

| Konu | Tetikleyici |
|---|---|
| Çok kullanıcı ve roller | Ekip kullanım talebi (Discussions'ta ≥ 10 oy) |
| Çok kiracılı ajans modu | Ajans kullanıcılarından somut talep |
| Ücretli sürüm: barındırılan MIA ve/veya ekip-kurumsal özellikler (çok kullanıcı, roller, SSO, denetim dışa aktarımı) | Yıldız sayısı ve kurumsal talep belirgin şekilde artınca (ürün sahibi kararı). CLA sayesinde lisans engeli yok. Açık kaynak çekirdekten hiçbir özellik geri çekilmez. |
| ClickHouse veya Quack ile çok süreç | Derin modda > 2 milyar olay ya da p95 hedefi kaçırılıyor |
| DuckLake ile zaman yolculuğu | `as_of` ihtiyacı `hist` görünümleriyle yetersiz kalırsa |
| GitHub App | Çok organizasyonlu kullanıcı talebi |
| Unity Ads, ironSource, Mintegral, Snap, Reddit Ads connector'ları | Topluluk talebi veya katkısı |
| Tenjin DataVault, AppsFlyer Data Locker | Kullanıcı talebi |
| Kampanya ve kreatif oluşturma | Yazma motoru 6 ay sorunsuz çalıştıktan sonra yeniden değerlendirme |
| Coolify, Railway, Render şablonları | P12 sonrası talep |
| ECB dışı kur kaynağı | ECB'de olmayan para birimi talebi |

---

## 24. Fazlar ve geçiş kapıları (tarihsiz; yalnızca bağımlılık sırası)

Sıra: **P0 → P1 → (P2 ∥ P3) → P4 → (P5 ∥ P6 ∥ P7 ∥ P8) → P9 → P10 → P11 → P12**

### P0 — Temel, kapılar ve masa başı spike'lar

- **Amaç:** Repo iskeleti, araç zinciri, makine kapıları, demo üreticisinin ilk hali ve dokümanla kapatılabilen spike'lar.
- **Kapsam:**
  - Repo (`BubiApps-LTD/mia`, özel), §18.2 iskeleti, `uv`, `pnpm`, ruff/mypy/eslint/tsc, pytest, Playwright iskeleti.
  - Lisans dosyaları, SPDX başlıkları, `lang:check`.
  - Dockerfile + compose (boş uygulama), `image:size`.
  - Kapı iskeletleri: `metrics:guard`, `writes:guard`, `writes:recovery`, `sandbox:test`, `secrets:test`, `egress:test`, `ssrf:test`, `replacement:test`, `erasure:test`, `mcp:budget`, `deprecations:check`, `catalog:check`, `instructions:lint`, `ci_guard.py`, `deps:check`.
  - Spike'lar: SP-01 (DuckDB 2.0.x seçimi), SP-07 (as-of tasarımı), SP-08 (MCP SDK + FastAPI + bearer).
- **Kabul:** `verify:batch` PASS; her kapı kasıtlı ihlalle bir kez FAIL gösterdi; spike sonuçları ADR.
- **Manuel:** ⏸M-01 (repo), ⏸M-03 (runner).

### P1 — Çekirdek platform · *Kritik yol*

- **Amaç:** Verinin güvenle yazılıp okunabildiği iskelet.
- **Kapsam:**
  - Vault (S-01), ana anahtar akışı, `mia rotate-key`.
  - `state.sqlite` şeması + Alembic.
  - Lake writer (atomik, manifest, V-01, V-02).
  - Warehouse builder (model grafiği, artımlı çalıştırma, `warehouse:rebuild`).
  - Katalog yükleyici, `meta.*`.
  - Proje modeli: `core.projects`, `core.connections`, `core.project_bindings`, asgari `link.campaign_app`; `project_id`'nin modelde türetilmesi (U-09).
  - Yazıcı + query worker süreçleri ve yayın kuşakları (D-22); değiştirme kuralları (V-02).
  - Zamanlayıcı (iş kuyruğu, öncelik, kaynak başına kova, boşluk taraması).
  - Connector sözleşmesi ve `connectors/base` (httpx izin listesi sarmalayıcısı, pencere bölme, yeniden deneme, fikstür kayıt aracı).
  - Demo üreticisi v1 (ham format).
  - CLI iskeleti (`init`, `doctor`, `demo`, `rebuild-warehouse`).
- **Kabul:** Demo verisi lake → core → katalog yolunu baştan sona geçiyor; `warehouse:rebuild` eşitliği; `egress:test` yeşil.

### P2 — Panel kabuğu ve kurulum sihirbazı

- **Amaç:** Kullanıcının kurulumu tamamlayabildiği panel.
- **Kapsam:** Kimlik doğrulama (S-06, isteğe bağlı TOTP), sihirbaz (§14.2), Projects (proje oluşturma, takma adlar, uygulamalar, proje kaynakları ve atamalar), Connections, Unassigned, kaynak kartı çerçevesi (form üretimi JSON şemadan), Data (katalog gezgini + salt okunur SQL konsolu), Settings, OpenAPI → TS istemcisi.
- **Kabul:** Playwright: sihirbaz demo moduyla baştan sona; erişilebilirlik denetimi (axe) sıfır kritik.

### P3 — MCP çekirdeği · *Kritik yol*

- **Amaç:** Ajanın demo verisini sorgulayabilmesi.
- **Kapsam:**
  - `MCPServer` mount, `server/discover` + `instructions.md`.
  - Okuma araçları: overview, `projects_list`, `project_resolve`, `project_overview`, catalog, sql (proje kapsamlı, yetki farkında SQL derleyici, token bütçesi), sync_status, entity_history; proje kısıtlı token'lar; `isolation:test`, `mcp:budget`.
  - `mia mcp-stdio` yerel köprüsü.
  - Sandbox (S-02), köken eki (U-03), bearer token yönetimi (panel MCP sekmesi), istemci yapılandırma parçaları, `mcp_calls` denetimi, `mcp:conformance`.
- **Kabul:** `scn_install_demo`; Claude Code, Cursor ve Codex CLI ile gerçek bağlantı denemesi (K4, kanıt ekran görüntüsü).

### P4 — Connector dalgası 1 (pilot için kritik) · *Kritik yol*

- **Amaç:** Q-01…Q-05'in ana verisi.
- **Kapsam:** C-01 RevenueCat, C-04 App Store Connect, C-05 Google Play, C-08 Google Ads, C-09 Meta Ads, C-10 Apple Ads, C-17 ECB FX. Her biri için: auth, discover, test, akışlar, normalize modeller, katalog, fikstürler, kontrat ve golden testleri, `live_get`. Panel kurulum rehberleri.
- **Kabul:** Her connector `connector:contract` + `scn_connect_source_fixture`; `scn_expired_credential_recovery`; geliştiricinin kendi hesabıyla `live-check` (K4).
- **Manuel:** ⏸M-04 (pilot kimlik bilgileri).

### P5 — Connector dalgası 2: analitik ve reklam geliri

- **Kapsam:** C-06 GA4 (varsayılan rapor tanımları, `source_query_ga4`), C-07 BigQuery köprüsü (Storage Read API), C-12 AdMob, C-13 AppLovin MAX (kısa saklama, V-06).
- **Kabul:** Kontrat ve golden testleri; GA4 kota koruması testi; MAX kaçırılan gün kurtarma testi.

### P6 — Connector dalgası 3: gelir alternatifleri, TikTok ve MMP'ler

- **Kapsam:** C-02 Adapty, C-03 Superwall, C-11 TikTok, C-14 AppsFlyer (plan algılama), C-15 Adjust, C-16 Tenjin.
- **Kabul:** Kontrat ve golden testleri; plan algılamanın erişilemeyen akışları kapatması.
- **Manuel:** ⏸M-05 (TikTok geliştirici onayı, isteğe bağlı).

### P7 — Bağlantı katmanı ve otomatik atama

- **Kapsam:** `link.campaign_app` (otomatik + elle; kampanya → uygulama → proje), `link.store_app`, `link.user_identity`, `link.attribution_claims`; panel Unassigned akışı; `hist.ad_entity_changes`; `as_of` sorguları; katalog örnek birleştirmeleri.
- **Kabul:** `scn_app_registry_mapping`, `scn_agent_troas_data_path`, `scn_as_of_query`; V-07 testi (olasılıksal eşleştirme yok).

### P8 — GitHub entegrasyonu

- **Kapsam:** PAT bağlantısı (hesap düzeyi), proje ↔ repo ataması, sığ kopya senkronu, `repo_*` araçları, S-04.
- **Kabul:** `repo:test`, `scn_funnel_with_repo`.

### P9 — Onaylı yazma motoru · *Kritik yol*

- **Kapsam:**
  - Öneri, doğrulama, koruma sınırları, onay (panel Actions bölümü, yeniden doğrulama), executor, bayatlık kontrolü, geri okuma, ters işlem, denetim.
  - §12.2 işlem kataloğu: 4 platform; TikTok yalnızca P6 tamamsa.
  - `actions_*` araçları, yazma kimliği ayrımı (D-13), yazma ana anahtarı.
- **Kabul:**
  - `writes:guard`, `scn_propose_approve_execute` (sahte API'lerle bütün işlem türleri; bayat, koruma sınırı ihlali, kısmi başarı, geri alma).
  - Gerçek hesapta en az bir küçük, geri alınabilir işlem (K4, P11 ile birlikte de olabilir).

### P10 — Uzak erişim ve OAuth

- **Kapsam:** OAuth 2.1 yetkilendirme sunucusu (RFC 9728, PKCE, RFC 8707, RFC 9207, CIMD + ön kayıt, isteğe bağlı DCR), compose `public` profili (Caddy), Cloudflare Tunnel ve Tailscale rehberleri, S-09.
- **Kabul:** `scn_oauth_remote_client`; claude.ai özel bağlayıcı ve ChatGPT geliştirici modu ile gerçek bağlantı (K4).

### P11 — Pilot: BubiApps'in kendi uygulamaları · *Kritik yol*

- **Amaç:** v1'in gerçek veriyle işe yaradığının kanıtı.
- **Kapsam:**
  - BubiApps sunucusunda kurulum.
  - Pilot uygulamaların (M-06) bütün kaynaklarının bağlanması, geçmiş veri çekiminin tamamlanması.
  - Claude Code ile Q-01…Q-08'in her biri için oturum.
  - En az bir onaylı yazma işlemi.
  - Hata ve sürtünme kaydı → düzeltmeler.
- **Kabul (K4, ürün sahibi):**
  - **Mutabakat:** 30 günlük dönem için MIA'daki harcama (ağ başına), store gelirleri ve RevenueCat geliri, platform arayüzlerindeki toplamlarla tolerans içinde (varsayılan ±%2; bilinen nedenler listesiyle) eşleşiyor. Bu bir ingestion kalite testidir, MIA metriği değildir; toplamları test betiği hesaplar.
  - `eval_agent_pack` geçti.
  - Q-01…Q-08 sorularının her birine ajan, MIA verisiyle, köken göstererek ve ürün sahibinin doğru bulduğu şekilde cevap verdi; desteklenmeyen kısımları açıkça belirtti.
  - Her platform × işlem türü kombinasyonu için doğrulama ve geri okuma anlamı belgelendi (P9 kabulünün devamı).
  - Onaylı bir yazma işlemi uygulandı ve doğrulandı.
  - Kurulum sürtünmeleri listelendi ve P12 öncesi kapatıldı.

### P12 — Açık kaynak lansman hazırlığı

- **Kapsam:**
  - README (GIF/kısa video, 3 adımda kurulum), CONTRIBUTING, SECURITY, CODE_OF_CONDUCT, issue/PR şablonları, Discussions, CLA botu (M-13).
  - Bakımcı canlı kontrol rutini ve `docs/deprecations.yaml` (R-01).
  - Hukuki inceleme sonucu `mcp_exposure` varsayılanları (M-12, S-10).
  - getmia.dev (§21), `install.sh`.
  - Sürüm iş akışı (imaj, cosign, SBOM), `scn_backup_restore_upgrade`.
  - Marka varlıkları.
  - Repoyu herkese açma (M-07 onayı).
- **Kabul:** Temiz bir makinede README'yi izleyen yeni bir kişi (ya da taze bir ajan) J-01'i yardımsız tamamlıyor; bütün kapılar yeşil; ürün sahibi onayı.
- **Manuel:** ⏸M-02 (alan adı), ⏸M-07, ⏸M-08, ⏸M-09.

---

## 25. Manuel işler ve dış bağımlılıklar

Bu işleri ajan yapmaz; ürün sahibi yapar (`TODO.md` manuel tablosu).

| # | İş | Blokladığı | Not |
|---|---|---|---|
| M-01 | `BubiApps-LTD/mia` özel reposunun açılmasını onayla (ajan `gh` ile açabilir) | P0 | |
| M-02 | `getmia.dev` alan adını kaydet; barındırma (Cloudflare Pages / GitHub Pages) ve site analitiği kararı | P12 | RDAP 2026-10-30'da boş gösterdi. **Erken alınması önerilir.** İsteğe bağlı: `usemia.dev` |
| M-03 | CI runner'ının yeri: bu makine mi, ayrı VM mi; etiket `[self-hosted, linux, mia-ci]` | P0 | blueprint-system kurulum sorusu. Repo açıldığında runner'ın izole VM'de olması önerilir (D-16). |
| M-04 | Pilot kimlik bilgileri: RevenueCat v2 key (+ export bucket), ASC API key (ilk kurulum için Admin), Play service account, Google Cloud OAuth istemcisi (Google Ads + AdMob), Meta system user token, Apple Ads API kullanıcısı + ES256 anahtar, GA4 service account, MAX report key, varsa MMP token'ları | P4, P5, P6 | Okuma kimlikleri önce; yazma kimlikleri P9'da |
| M-05 | TikTok for Business geliştirici kaydı ve uygulama onayı (şirket e-postası ve sitesi) | P6 (TikTok) | 2-3 iş günü inceleme (SP-11) |
| M-06 | Pilot uygulama listesi (öneri: 2-3 uygulama; en az biri iOS + Android, en az biri reklam geliri olan) | P11 | |
| M-07 | Repoyu herkese açma onayı | P12 | |
| M-08 | Kaynak logolarının kullanım yönergelerini onayla (landing) | P12 | |
| M-09 | "MIA – Mobile Intelligence Agent" için marka araştırması (TÜRKPATENT, EUIPO/WIPO) | — | Önerilir; "MIA" tek başına zayıf |
| M-10 | Pilot sunucusu (BubiApps'in mevcut sunucularından biri veya bu makine) ve gerekirse herkese açık HTTPS adı (P10 testi için) | P10, P11 | |
| M-11 | GitHub fine-grained PAT (pilot repoları; Contents: read, Metadata: read) | P8, P11 | |
| M-12 | Hukuki inceleme: Meta, Google, Apple, TikTok, AppsFlyer/Adjust/Tenjin veri kullanım şartları ile platform verisinin kullanıcının seçtiği LLM sağlayıcısına MCP üzerinden gitmesi (D-23) | P12 | Kişisel veri ve kısıtlı alanlar için `mcp_exposure` varsayılanlarını belirler |
| M-13 | CLA metnini onayla ve CLA Assistant botunu kur | P12 (ilk dış PR'dan önce) | D-17 |

---

## 26. Spike'lar (doğrulanacak varsayımlar)

| # | Soru | Yöntem | Başarı ölçütü | Başarısız olursa | Faz |
|---|---|---|---|---|---|
| SP-01 | Yazıcı + query worker + yayın kuşakları (DuckDB 2.0.0): kuşak yayımlama süresi ve disk maliyeti, `READ_ONLY` açılış, kilitli ayarlarla Parquet okuma, worker OOM/spill sırasında ingestion'ın sürmesi, `max_execution_time` | Yük testi (demo verisi ×100) | Ingestion etkilenmiyor; kuşak yayımlama < 30 sn (10 GB); p95 hedefleri | Kuşak yerine Parquet dışa aktarımı ya da DuckDB "Quack" ile tek sunucu (ADR) | P0 |
| SP-02 | Meta: (a) Limited katman günlük senkron + 20 yazma/gün'e yetiyor mu; (b) 12 aylık reklam × ülke × eylem geçmiş çekiminin süresi, iş sayısı ve hata kodları; (c) durum, bütçe, teklif ve ülke yazmaları üç kampanya türünde (eski Advantage+ / yeni Advantage+ app / manuel app) API ile mümkün mü; (d) `geo_locations` güncellemesinin davranışı | Gerçek hesapla deneme | (a)–(d) belgelendi; `actions_capabilities` matrisi dolduruldu | Full Access başvuru rehberi; yazmayı kuyrukla yay; desteklenmeyen türde `manual_required` | P4 |
| SP-03 | RevenueCat: export kolonlarının `core.transactions`, `core.customer_attributes` ve atıf alanlarıyla eşlemesi (özellikle `$mediaSource`, `$campaign`, `$appleAds*` JSON'da var mı); REST taramasının süresi (10k, 100k, 1M müşteri) | Gerçek proje + ölçüm (**P4'ün ilk işi**) | Eşleme tablosu tam; 100k müşteri < 6 saat | Eksik alanlar için REST zorunlu; büyük projelerde webhook yolu | P4 |
| SP-04 | GA4 kota bütçesi: 20 uygulama × varsayılan rapor seti × 14 günlük düzeltme günlük kotaya sığıyor mu? | Hesap + deneme | Mülk başına günlük kotanın < %40'ı | Rapor setini küçült; düzeltmeyi 7 güne indir | P5 |
| SP-05 | BigQuery Storage Read API'nin gerçek maliyeti (okuma + ağ çıkışı) | Gerçek proje, fatura | Günde 1M olay için ayda < $2 | Extract → GCS yolu varsayılan | P5 |
| SP-06 | ASC Analytics Reports geçmiş derinliği, snapshot sıklığı, inaktivite durdurma kuralı; Finance parametreleri | Gerçek hesap | Davranış belgelendi | Bağlantı anında başlatma vurgusu; boşluk kaydı | P4 |
| SP-07 | `as_of` için en iyi uygulama: tablo makroları mı, şema yeniden yönlendirme mi, DuckLake mi | Prototip | Doğru sonuç + < 2× sorgu süresi | Yalnızca `hist.*_versions` üzerinden elle filtre | P0 |
| SP-08 | MCP SDK 2.x: FastAPI mount, bearer doğrulama kancası, host doğrulaması, 2025-11-25 istemcileriyle uyum; Claude Code, Cursor, Codex, Gemini CLI bağlantısı | Prototip | Dört istemci bağlanıyor ve araç çağırıyor | Kendi ASGI bearer middleware'i | P0 |
| SP-09 | Google Ads: App kampanyasında ad group durdurma; dönüşüm eylemi ayarlarından atıf penceresi türetme; `change_event` kapsamı; Explorer kotası yeterliliği | Gerçek hesap + doküman | Davranış belgelendi | İşlemi yalnızca kampanya düzeyine indir; rehberde "In production" zorunlu | P4 |
| SP-10 | Apple Ads Platform API: rapor ve yazma uç noktaları gerçek hesapta; hız sınırı davranışı | Gerçek hesap | §10.12 doğrulandı | Uyarlama ADR'si | P4 |
| SP-11 | TikTok: BubiApps geliştirici onboarding süresi; rapor geçmiş derinliği; düzeltme penceresi | Başvuru + deneme | Onay + davranış belgelendi | TikTok "deneysel" etiketiyle | P6 |
| SP-12 | Derin mod depolama ve sorgu: olay başına Parquet boyutu, lake dosya sayısı ve açılış süresi, huni biçimli sorguların eşzamanlı ingestion altındaki süresi (gerçek BubiApps verisi) | Ölçüm | §8.9 tahminleri ±%50; §17 hedefi kesinleşti | Bölümleme veya sıkıştırma ayarı ADR'si | P5 |
| SP-13 | AdMob: service account desteği (resmî), kota, geçmiş derinliği, tahmini kazancın kesinleşme süresi | Doküman + deneme | Belgelendi | Düzeltme penceresini uzat | P5 |
| SP-14 | Superwall Query API veri saklama süresi ve tablo şemalarının kararlılığı | Doküman + deneme | Belgelendi | Webhook ek yolu | P6 |
| SP-15 | Adjust ve Tenjin: plan bazında API erişimi, uç noktalar, geçmiş; Adapty export plan koşulu | Doküman + deneme hesabı | Belgelendi | Connector'ı "deneysel" işaretle | P6 |
| SP-16 | Apple özel ürün sayfaları ve Product Page Optimization sonuçları, Google Play mağaza listesi deneyleri API'de veya analitik raporlarda var mı? Apple Ads reklamlarının ürün sayfası referansı geliyor mu? | Doküman + gerçek hesap | Belgelendi; varsa akış, yoksa `meta.caveats` + `meta.capabilities` kaydı | Kapsam dışı olarak belgelenir | P4 |
| SP-17 | MMP'lerin SKAN/AAK rapor akışları (AppsFlyer, Adjust, Tenjin) ve Meta AMM verisinin MMP üzerinden erişimi ve kullanım şartları | Doküman + deneme hesabı | Akış tanımları + kısıt notları | Yalnızca ağların kendi SKAN verisi | P6 |

---

## 27. Riskler

| # | Risk | Olasılık / Etki | Azaltma | Tetikleyici ve yanıt |
|---|---|---|---|---|
| R-01 | Dış API değişiklikleri (son 12 ayda en az 4 kırıcı değişiklik: Meta eski Advantage+ API kapanışı ve atıf penceresi kaldırma, Google developer token sonu, Apple Ads v5 kapanışı, Apple yaş/cinsiyet atıf değişikliği) | Yüksek / Orta | T-08 tek sabit; kontrat testleri; **bakımcı tarafında zamanlanmış canlı kontrol** (BubiApps hesaplarıyla her connector için `live-check`, `/home/mahir/routines` rutini; sonuç `connector-health` raporu); **`docs/deprecations.yaml`** (tarih + sorumlu; `deprecations:check` T-08 sabitleriyle karşılaştırır); `meta.streams`'te `api_version` ve bilinen kapanış tarihi | Kapanışa 60 gün kala bakım işi otomatik açılır |
| R-02 | Kurulum sürtünmesi: kullanıcılar kimlik bilgisi adımlarında takılır (OAuth istemcisi, ES256 anahtarları, service account rolleri) | Yüksek / Yüksek | Adım adım panel rehberleri, test mesajında eksik iznin adı, demo modu, pilotta ölçüm | Pilotta en çok takılınan 3 adım için ek otomasyon |
| R-03 | TikTok bireysel geliştiricileri kabul etmiyor | Kesin / Düşük-orta | Kaynak kartında açık uyarı; TikTok isteğe bağlı | — |
| R-04 | Ajanın hatalı analizle kötü bir yazma önermesi | Orta / Yüksek | Onay zorunlu, koruma sınırları, kanıt sorguları panelde, geri alma, varsayılan kapalı yazma | Denetim kaydında örüntü → koruma sınırı varsayılanlarını sıkılaştır |
| R-05 | Prompt injection (kampanya adı, yorum metni üzerinden) | Orta / Orta | S-08, U-02 (injection en kötü ihtimalle öneri oluşturur, yürütemez) | — |
| R-06 | Açık kaynak bakım yükü (issue, connector talepleri) | Orta / Orta | Connector SDK ve rehberi, katkı şablonları, açık "kapsam dışı" listesi (§6.2) | Bakımcı sayısı artırma |
| R-07 | "MIA" adı aranabilirlik ve çakışma (ör. Memory Intelligence Agent) | Orta / Düşük | Tam ad + getmia.dev; marka araştırması (M-09) | Yeniden adlandırma ADR'si |
| R-08 | Ölçek: derin modda büyük olay hacmi tek süreç DuckDB'yi zorlar | Düşük-orta / Orta | Bölüm budama, bellek dışı çalışma, saklama politikası, SP-12 | Ertelenmiş ClickHouse/Quack kararı |
| R-09 | Platform politikası: otomatik reklam değişikliklerine kısıt veya hesap riski | Düşük / Yüksek | İnsan onayı, hız sınırlarına uyum, platform kısıtları sabit kodlu | Platform bazında yazmayı kapatma |
| R-10 | AGPL ve CLA bazı şirketlerin ve katkıcıların benimsemesini yavaşlatır | Orta / Düşük | Hedef kitle indie ve küçük stüdyolar; self-host kullanımı AGPL'den etkilenmez; CLA metni kısa ve açık | Talep olursa ticari lisans (CLA sayesinde mümkün) |
| R-11 | GA4 Data API'nin huni uç noktası alpha; değişebilir | Orta / Düşük | `source_query_ga4` sürüm sabiti; derin mod alternatifi | Uç nokta değişince güncelleme |

---

## 28. Ürün sahibine açık sorular

Bu sorular blueprint'i bloklamaz; varsayılan seçimle ilerlenir ve ilgili fazda netleşir.

1. **Pilot uygulamaları (M-06):** Hangi 2-3 uygulama? Varsayılan: ajan BubiApps repolarından RevenueCat ve Firebase kullanan, reklam harcaması olan uygulamaları listeler ve önerir.
2. **CI runner yeri (M-03):** Varsayılan: bu makine, `mia-ci` etiketiyle. Repo açılmadan önce izole VM'e taşınır.
3. ~~Katkı modeli~~ **Karar verildi:** CLA (D-17).
4. **Site analitiği (getmia.dev):** Varsayılan: çerezsiz Cloudflare Web Analytics, ya da hiç analitik yok.

---

## 29. Kaynakça

Erişim tarihi 2026-10-30.

**Ürün ve pazar**
- Supermetrics alternatifleri: https://segmentstream.com/blog/articles/supermetrics-alternatives
- Pazarlama için MCP rehberi: https://www.growthspreeofficial.com/blogs/mcp-servers-b2b-saas-marketing-complete-guide
- mobile-ads-agent: https://github.com/iosdevmax/mobile-ads-agent
- 50 U.S.C. §3513: https://www.law.cornell.edu/uscode/text/50/3513

**Reklam ağları**
- Google Ads sürüm notları: https://developers.google.com/google-ads/api/docs/release-notes
- Google Ads developer token sonu: https://developers.google.com/google-ads/api/docs/api-policy/developer-token
- Google Ads kotalar: https://developers.google.com/google-ads/api/docs/best-practices/quotas
- Google Ads App kampanya raporlama: https://developers.google.com/google-ads/api/docs/app-campaigns/reporting
- Google Ads App kampanya oluşturma: https://developers.google.com/google-ads/api/docs/app-campaigns/create-campaign
- Google Ads tarih aralıkları: https://developers.google.com/google-ads/api/docs/query/date-ranges
- Google Ads MCP: https://developers.google.com/google-ads/api/docs/developer-toolkit/mcp-server
- Meta Graph API changelog: https://developers.facebook.com/docs/graph-api/changelog
- Meta yetkilendirme: https://developers.facebook.com/docs/marketing-api/get-started/authorization
- Meta Insights en iyi uygulamalar: https://developers.facebook.com/docs/marketing-api/insights/best-practices
- Meta hız sınırları: https://developers.facebook.com/documentation/ads-commerce/marketing-api/overview/rate-limiting.md
- Meta bütçeler: https://developers.facebook.com/documentation/ads-commerce/marketing-api/bidding/overview/budgets.md
- Meta teklif stratejileri: https://developers.facebook.com/documentation/ads-commerce/marketing-api/bidding/overview/bid-strategy.md
- Meta atıf pencereleri güncellemesi: https://developers.facebook.com/blog/post/2025/10/16/ads-insights-api-metric-availability-updates/
- Meta Install Referrer: https://developers.facebook.com/docs/app-ads/meta-install-referrer
- TikTok API v1.3: https://business-api.tiktok.com/portal/docs/marketing-api/v1.3
- TikTok hız sınırları: https://business-api.tiktok.com/portal/docs/rate-limits/v1.3
- Apple Ads Platform API changelog: https://developer.apple.com/documentation/apple-ads-platform-api/changelog-apple-ads-platform-api
- Apple Ads OAuth: https://developer.apple.com/documentation/apple-ads-platform-api/implementing-oauth-for-the-apple-ads-platform-api
- Apple Ads raporlar: https://developer.apple.com/documentation/apple-ads-platform-api/reports
- Apple Ads hız sınırları: https://developer.apple.com/documentation/apple-ads-platform-api/rate-limits
- AdServices attribution token: https://developer.apple.com/documentation/adservices/aaattribution/attributiontoken()

**Store ve gelir**
- ASC token üretimi: https://developer.apple.com/documentation/appstoreconnectapi/generating-tokens-for-api-requests
- ASC hız sınırları: https://developer.apple.com/documentation/appstoreconnectapi/identifying-rate-limits
- ASC Sales raporları: https://developer.apple.com/documentation/appstoreconnectapi/get-v1-salesreports
- ASC rapor yayın zamanları: https://developer.apple.com/help/app-store-connect/reference/sales-and-trends-reports-availability
- ASC Analytics Reports API: https://developer.apple.com/help/app-store-connect-analytics/overview/analytics-reports-api
- ASC veri düzeltmeleri: https://developer.apple.com/documentation/analytics-reports/data-completeness-corrections
- Google Play rapor indirme (bucket): https://support.google.com/googleplay/android-developer/answer/6135870
- Play Developer Reporting API: https://developers.google.com/play/developer/reporting/metricset-intro
- Play voided purchases: https://developers.google.com/android-publisher/voided-purchases
- RevenueCat API v2: https://www.revenuecat.com/docs/api-v2
- RevenueCat müşteri öznitelikleri: https://www.revenuecat.com/docs/customers/customer-attributes
- RevenueCat Apple Ads: https://www.revenuecat.com/docs/integrations/attribution/apple-search-ads
- RevenueCat webhooks: https://www.revenuecat.com/docs/integrations/webhooks
- RevenueCat Scheduled Data Exports: https://www.revenuecat.com/docs/integrations/scheduled-data-exports
- Adapty export analytics: https://adapty.io/docs/export-analytics-api-authorization
- Adapty S3 export: https://adapty.io/docs/s3-exports
- Superwall Query API: https://superwall.com/docs/dashboard/guides/query-clickhouse
- Superwall webhooks v2: https://superwall.com/docs/integrations/webhooks/v2

**Analitik, reklam geliri, MMP**
- GA4 runReport: https://developers.google.com/analytics/devguides/reporting/data/v1/rest/v1beta/properties/runReport
- GA4 runFunnelReport: https://developers.google.com/analytics/devguides/reporting/data/v1/rest/v1alpha/properties/runFunnelReport
- GA4 kotalar: https://developers.google.com/analytics/devguides/reporting/data/v1/quotas
- GA4 API şeması: https://developers.google.com/analytics/devguides/reporting/data/v1/api-schema
- GA4 tazelik: https://support.google.com/analytics/answer/11198161
- GA4 veri saklama: https://support.google.com/analytics/answer/7667196
- GA4 BigQuery export: https://support.google.com/analytics/answer/9358801
- GA4 export limitleri: https://support.google.com/analytics/answer/9823238
- BigQuery fiyatlandırma: https://cloud.google.com/bigquery/pricing
- BigQuery sandbox: https://docs.cloud.google.com/bigquery/docs/sandbox
- BigQuery dışa aktarma: https://docs.cloud.google.com/bigquery/docs/exporting-data
- AdMob network raporu: https://developers.google.com/admob/api/v1/reference/rest/v1/accounts.networkReport/generate
- AppLovin MAX Revenue Reporting: https://support.applovin.com/en/max/reporting-apis/revenue-reporting-api/
- AppLovin MAX User-Level: https://support.applovin.com/en/max/reporting-apis/user-level-ad-revenue-api/
- AppsFlyer raw installs: https://dev.appsflyer.com/hc/reference/get_app-id-installs-report-v5
- AppsFlyer kotalar: https://support.appsflyer.com/hc/en-us/articles/207034366
- AppsFlyer planlar: https://support.appsflyer.com/hc/en-us/articles/115000136303
- Adjust Report Service: https://dev.adjust.com/en/api/rs-api/
- Adjust ham veri: https://help.adjust.com/en/article/raw-data-exports
- Tenjin fiyat: https://tenjin.com/pricing
- Tenjin DataVault: https://tenjin.com/docs/datavault

**Platform teknolojisi**
- MCP sürümleme: https://modelcontextprotocol.io/specification/versioning
- MCP 2026-07-28 changelog: https://modelcontextprotocol.io/specification/2026-07-28/changelog
- MCP yetkilendirme: https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization
- MCP araçlar: https://modelcontextprotocol.io/specification/2026-07-28/server/tools
- MCP Python SDK: https://pypi.org/project/mcp/
- Claude Code MCP: https://code.claude.com/docs/en/mcp
- Claude özel bağlayıcılar: https://claude.com/docs/connectors/custom
- Cursor MCP: https://cursor.com/docs/context/mcp
- DuckDB 2.0 duyurusu: https://duckdb.org/2026/10/21/announcing-duckdb-200
- DuckDB eşzamanlılık: https://duckdb.org/docs/2.0/connect/concurrency.html
- DuckDB güvenlik: https://duckdb.org/docs/2.0/operations_manual/securing_duckdb/overview.html
- DuckDB hive bölümleme: https://duckdb.org/docs/2.0/data/partitioning/hive_partitioning
- DuckLake zaman yolculuğu: https://ducklake.select/docs/stable/duckdb/usage/time_travel
- GitHub PAT: https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens
- GitHub code search: https://docs.github.com/en/rest/search/search
- OWASP Cryptographic Storage: https://cheatsheetseries.owasp.org/cheatsheets/Cryptographic_Storage_Cheat_Sheet.html
