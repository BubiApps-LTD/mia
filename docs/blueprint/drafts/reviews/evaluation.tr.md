# MIA blueprint v1: iki bağımsız incelemenin değerlendirmesi (2026-10-30)

**Girdiler:**
- `codex-yunus.md`: GPT-6.1-Sol, Codex 2 Yunus hesabı, web araması açık. 24 bulgu.
- `sonnet.md`: Claude Sonnet 5.5. 25 bulgu.

İki incelemede tekrar eden bulgular birleştirildi; sonuçta 31 benzersiz madde kaldı. En etkili iddiaları kendim de doğruladım:

| İddia | Sonuç | Kaynak |
|---|---|---|
| Meta, Advantage+ App/Shopping (AAC/ASC) kampanyalarının API'den güncellenmesini kapattı | Doğrulandı | Meta dev blog, 2026-02-13 |
| DuckDB'de `memory_limit`, `threads`, `enable_external_access`, `lock_configuration` ve `allowed_directories` global; `max_execution_time` diye bir ayar var | Doğrulandı | duckdb.org configuration |
| RevenueCat export'unda yalnızca Transactions ve In-App Currency beslemeleri var | Doğrulandı | RevenueCat docs |
| RevenueCat export'unda `refunded_at` yok (Sonnet'in iddiası) | **Yanlış:** kolon var; öznitelikler JSON kolonlarında geliyor | RevenueCat docs |
| DuckDB 2.0.1 kararlı sürüm olarak çıktı | **Çıkmadı:** yalnızca dev ön sürümleri var | PyPI |

## Kabul edilen düzeltmeler

### A. Kritik (önce düzeltilecek)

1. **Hayalet satır** (Sonnet F-02, Codex F-02). Satır bazlı "en son çekim geçerli" kuralı, kaynak bir satırı düzeltmede silerse eskisini sonsuza kadar `core`'da tutar.
   - Düzeltme: her akış `replacement_scope` beyan eder (`append` / `keyed_upsert` / `replace_scope`).
   - `core`, kapsamı kapsayan en yeni çekimin satırlarından oluşur.
   - Kaybolan satırlar `hist`'te `retracted_at` alanıyla tutulur.
   - Kaynağın kendi revizyon sırası (`processingDate` gibi) kullanılır.
2. **DuckDB ayarları global** (Sonnet F-01, Codex F-17).
   - Düzeltme: container içinde ayrı bir "query worker" süreci çalışır.
   - Yazıcı süreç her model çalışmasından sonra salt okunur bir "yayın kuşağı" (generation) üretir. Worker bunu kendi `memory_limit`, `threads`, `max_execution_time` ve kilitli ayarlarıyla açar.
   - Ham Parquet'e erişim `allowed_directories` ile sınırlanır.
   - SP-01 izolasyon testini de kapsar.
3. **Proje izolasyonu görünümle sağlanamaz; `project_id` yanlış yerde yazılıyor** (Codex F-01, Sonnet F-12).
   - Düzeltme: SQL ayrıştırıcıyla ilişki ve fonksiyon izin listesi uygulanır.
   - Önbellek ve `query_id`, token + proje + yetki sürümüne bağlanır.
   - `project_id` ham veriye yazılmaz; `core`'da atamalarla join edilerek hesaplanır, böylece yeniden atama geçmişi de düzeltir.
   - Asgari `link.campaign_app` ve atama modeli P1–P2'ye çekilir.
   - İzolasyon testleri bütün araçları, kaynakları, meta veriyi ve hata mesajlarını kapsar.
4. **Yazma güvenliği** (Codex F-03, F-16; Sonnet F-23).
   - "Gönderildi, sonuç bilinmiyor" (`unknown/reconciling`) durumu eklenir.
   - Kalıcı gönderim niyeti, idempotency anahtarı, varlık başına sıralama ve onayın tek kullanımlık tüketilmesi.
   - Yürütme anında koruma sınırları yeniden kontrol edilir ve hesap limiti rezerve edilir.
   - Bayatlık yalnızca işlemin dokunduğu alanlarda ve durum alanında kontrol edilir.
   - Durdurulmuş kampanyayı açmak bütçe riski sayılır ve koruma sınırına tabidir.
   - "Tümünü onayla" yalnızca sınırların altındaki işlemler için kullanılabilir.
   - Geri almanın harcanmış parayı ve öğrenme durumunu geri getirmediği açıkça yazılır.
5. **Meta Advantage+ kısıtı** (Sonnet F-03; doğrulandı).
   - Kampanya türü alanları eklenir: `smart_promotion_type`, `advantage_state`, bütçe düzeyi.
   - P4 spike'ı 3 kampanya türünde yazmayı test eder.
   - API reddederse öneri "Ads Manager'da elle uygula" adımına düşer; MIA sonucu geri okuyup doğrular.
   - Bu, kilitli karar #8 içinde kalan bir yedek yoldur.

### B. Veri modeli eksikleri

6. Kreatif ve asset tabloları: `core.creatives`, `core.ad_creative_map`, Google asset performansı ve `performance_label` (`vendor_reported`).
7. Platformların kendi değişiklik geçmişi: Google `change_event` (30 gün), Apple audit (6 ay), Meta activities. Bunlar kısa saklamalı kaynaklar listesine (V-06) eklenir. `effective_at`, `observed_at` ve aktör ayrı tutulur.
8. Yapılandırma tarihçesi: fiyat ve ülke fiyat noktası, offering, paywall, deney katılımı ve gösterimi; uygulama sürümü ↔ commit eşlemesi.
9. SKAN 4 / AdAttributionKit şeması (`framework`, `postback_sequence`, `coarse` ve `fine` değerler, `source_identifier`…). MMP'lerin SKAN akışları ve dönüşüm değeri şemasının tarihli arşivi eklenir.
10. Kampanya ve dönüşüm yapılandırması: optimizasyon olayı, atıf ayarı, öğrenme ve teslim durumu, birincil dönüşüm eylemi, `ConversionAction` ayarları.
11. Gelir modeli:
    - İşlem gözlemleri ile yaşam döngüsü olayları ayrı tablolara ayrılır.
    - Aynı mağaza işleminin farklı kaynaklardaki kopyaları birbirine bağlanır.
    - RevenueCat: işlemler export'tan, müşteri ve abonelik durumu REST ile alınır (SP-03 erken faza çekilir).
    - Alias'lar `link.user_alias` tablosunda tutulur.
    - Kurulum, yeniden kurulum ve yeniden etkileşim için "edinme bölümleri" (acquisition episodes) tutulur.
12. Toplanabilirlik: seviye ve ülke tanecikliği ayrı tablolara bölünür; `meta.columns` tablosuna `additivity` etiketi eklenir. Bu bir belge özelliğidir, hesap değildir.
13. Apple Ads arama terimi popülerliği akışı (ülke ve tür bazında) eklenir.
14. Apple kampanya → uygulama eşlemesi `promotedObjectType = APPSTORE_APP` ve `promotedObjectId` üzerinden yapılır (`adamId` değil).

### C. Sektör düzeltmeleri

15. "iOS'ta Meta ve TikTok için kullanıcı bazında atıf yok" ifadesi fazla kesin (Meta AMM var). Yerine kaynak bazında kullanılabilirlik tablosu konur (`meta.caveats`).
16. Düzeltme penceresi ile atıf olgunluğu ayrı kavramlardır. Google dönüşüm penceresi 90 güne kadar çıkabilir. Pencereler ayarlardan türetilir ve periyodik derin tarama yapılır.
17. Yetenek meta verisi eklenir:
    - GA4 standart mod kullanıcı bazında birleştirme yapamaz; J-06 buna göre düzeltilir.
    - AdMob kampanya veya kohort bazında reklam geliri vermez. Derin modda Firebase `ad_impression` olayları ya da MAX user-level verisi gerekir.
18. Meta Insights kotası ve geçmiş veri çekimi: istekler gün ve kampanya parçalarına bölünür, metrik setleri saklama süresine göre ayrılır, önce son 30 gün çekilir. J-01 beklentisi buna göre düzeltilir.
19. Google OAuth "Testing" modundaki 7 günlük token ömrü bilinen bir davranış; spike değil, kurulum rehberi maddesi olur.
20. DuckDB 2.0.1 henüz yok. 2.0.0'a kilitlenir (ADR); yama sürümü çıkınca testlerden geçerse yükseltilir.

### D. Güvenlik ve hukuk

21. Gizlilik vaadi dürüstleştirilir: ajan bulutta çalışıyorsa sorgu sonuçları LLM sağlayıcısına gider.
    - `pii_class` etiketi eklenir.
    - Alan bazında MCP gösterim politikası: göster / tutarlı hash / gizle.
    - Silme (erasure) istisnası ve `mia purge` komutu.
    - Platform şartları için hukuki inceleme manuel işi (M-12).
22. Prompt injection ile veri sızdırma: repo çıktısı da güvenilmeyen veri olarak işaretlenir, öneri gerekçesi düz metin gösterilir, token bazında tablo izin listesi tutulur.
23. Dışa çıkış kuralı git, gRPC ve OAuth CIMD çağrılarını kapsamıyor. Ağ yolu envanteri çıkarılır, yönlendirme ve adres doğrulaması yapılır, SSRF koruması eklenir.
24. Yedek tutarlılığı: yayın kuşağı sınırı ortak tutulur, tam yedek lake'i de içerir, geri yükleme testi P11'den önce yapılır.

### E. İşletim ve kabul

25. MCP çıktı limiti: Claude Code varsayılan olarak 25k token kabul ediyor. Limitler token bazlı olur, köken bilgisi başa konur, JSON'un metin kopyası yerine kompakt tablo döner.
26. Küçük dosya patlaması: çekim başına tek dosya, `source_date` kolon olarak, kapalı pencereler varsayılan olarak sıkıştırılır.
27. Pilot kabulü:
    - Platform toplamlarıyla mutabakat yapılır (MIA dışında, test olarak).
    - Demo verisinde bilinen doğrular üzerinden ajan değerlendirme paketi çalıştırılır; beklenen retler de test edilir.
28. API kayması: bakımcı tarafında periyodik canlı kontrol (routines repo) ve kullanım dışı kalma takvimi (`docs/deprecations.yaml`).
29. Claude Desktop için `mia mcp-stdio` yerel köprüsü (P3) ve sonra MCPB paketi. İnternete açmak gerekmez.
30. NFR tutarsızlıkları düzeltilir: 2,5M olay/gün örneği 1M export limitiyle çelişiyor; huni p95 hedefi eşzamanlı ingestion altında ölçülür.
31. Store deneyleri ve özel ürün sayfası verisinin API'de olup olmadığı yeni spike SP-16 ile kontrol edilir.

## Atılan veya değiştirilen öneriler (kararlarımızla çelişen)

- **Codex F-19, "kısıtlı veriyi varsayılan olarak toplanmış (aggregate) halde sun" kısmı:** Toplamak hesaplamadır ve kilitli karar #1 (MIA hesaplama yapmaz) ile çelişir. Atıldı. Yerine alan bazında göster/hash/gizle politikası kondu.
- **Sonnet F-08, "`refunded_at` yok" kısmı:** Olgusal olarak yanlış. Atıldı; bulgunun geri kalanı kabul edildi.
- Kilitli kararları doğrudan değiştirmeyi öneren başka bulgu yok. Sonnet'in "Meta yazma yedeği" itirazı karar #8 içinde kaldığı için kabul edildi (madde 5).

## Ürün sahibine karar

- **Katkı modeli: DCO mu, CLA mı** (Sonnet F-24). İleride barındırılan veya ücretli bir sürüm ihtimali varsa repo herkese açılmadan önce CLA seçilmeli. Bu ihtimal yoksa DCO kalır ve §23.2'deki "barındırılan MIA" satırı silinir.
