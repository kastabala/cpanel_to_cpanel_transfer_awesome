---
title: "Tamamlanan aktarımları Drive yedeğinden tekrarlama - Plan"
type: feat
date: 2026-12-12
deepened: 2026-12-12
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Tamamlanan aktarımları Drive yedeğinden tekrarlama - Plan

## Goal Capsule

- **Amaç.** Operatör, kaynak hesap artık erişilemez olsa bile önceki aktarımda saklanan dosyaları seçtiği hesaba yeniden yerleştirebilir.
- **Yöntem.** Mevcut şifreli arşive bağlı ayrı deneme ve onaylı yayınlama akışı (KTD1–KTD6).
- **Yetki.** Kullanıcının onayladığı kapsam ve `AGENTS.md` geçerlidir. R3–R7 sağlanamıyorsa yayın durur.
- **Teslim.** Geliştirici tek PR içinde önce aynı hedefi, ardından koşullu farklı hedefi doğrular. Operatör gerçek hesap kullanımını ayrıca onaylar. Plan onayı gerçek aktarım izni vermez.

---

## Product Contract

### Summary

Operatör **Tamamlandı** satırında **Yedekten tekrar aktar** seçeneğini açar. Önce hedefi ve yedeği doğrular, sonra yapılacak değişiklikleri inceleyerek onaylar. Her denemenin sonucu geçmişte ayrı görünür.

### Problem Frame

Bugün **Tekrar dene** yarıda kalan işleri kurtarır. Tamamlanmış bir işte hedefin geçici kopyaları temizlendiği için operatör eski kopyayı panelden tekrar kullanamıyor. Kaynak değişmiş veya kapanmış olabilir.

12 Aralık 2026 tarihli yerel geçmiş incelemesinde tamamlanmış 29 kaydın tümünde Drive klasör kimliği, üç klasör ve posta eşleşmesi vardı. 28 kayıtta şifreli arşiv özeti, 27 kayıtta kullanılabilir görünen bağlantı kaydı bulundu. Bunlar uygunluk adaylarıdır. Drive nesnelerinin ve uzak anahtarların varlığı henüz doğrulanmadı.

### Key Decisions

- **Önce aynı hesap, ardından uygun başka hesap.** Governs R1, R2. (session-settled: user-approved — reuse the existing backup before creating independent backups because completed transfers already have encrypted archives)
- **Her denemeye ayrı geçmiş.** Governs R8, R9. (session-settled: user-approved — preserve the first result over reopening a successful job because later attempts can fail)
- **Yeni postada dur.** Governs R5, R6. (session-settled: user-approved — stop before publishing over automatic merging because the destination may have received newer messages)

### Requirements

**Yedek ve hedef**

- R1. İlk başarılı kayıttan, ilk hedef varsayılan seçili olarak, özgün klasör kapsamıyla tekrar aktarım başlatılabilir. Panel yalnız `public_html`, `etc` ve `mail` kapsamını kabul eder.
- R2. Farklı hedef, ilk hedefteki anahtar kullanılabiliyorsa ve yeni hedef güvenle doğrulanabiliyorsa seçilebilir. Uygunluk engeli ve düzeltilebilir nedeni görünür.
- R3. Operatör veriyi hazırlamaya izin vermeden önce yedek kimliğini, tarihini, kapsamını, boyutunu ve erişim verilecek hesapları görür. Kayıtlı erişim eksikse yalnız gereken hedef bilgilerini girer.
- R4. Kaynağa bağlanmadan, yeniden arşivlemeden ve yeniden yüklemeden doğrulanmış Drive kopyası kullanılır. Dosya içeriği panelden geçmez.

**Yayın ve sonuç**

- R5. Panel aynı dosyaları korur, yalnız eksikleri ekler. Farklı içerik, yeni posta, belirsiz posta durumu, yetersiz kapasite veya bütünlük hatası tüm kapsamın yayınını engeller.
- R6. Operatör eklemeleri, korunacakları, posta ve kota işlemlerini ve çakışmaları görür. Nihai dosya veya cPanel değişikliği yalnız güncelliği doğrulanmış planın açık onayıyla yapılır.
- R7. Yalnız dosyaları ve kapsama giren postaları doğrulanmış denemeler **Tamamlandı** olur. Kanıt yetersizse gerekçe ve yapılan değişiklikler görünür.

**Geçmiş ve gizlilik**

- R8. Her yeni deneme hedefi, başlangıcı, sonucu ve varsa doğrulanmış bitişiyle ayrı kaydedilir. Yeniden bağlanma aynı denemeyi kullanır.
- R9. İlk başarı ve ortak yedek bağlı denemeler boyunca korunur. Bir denemenin silinmesi veya temizliği diğer kayıtları etkilemez.
- R10. Şifreler yalnız yerel şifreli bağlantı deposunda saklanır. Sırlar API yanıtlarına, iş kayıtlarına, komut satırına veya günlüklere girmez.

### Acceptance Examples

- AE1. Kaynak kapalı ve sitede bir dosya eksik. Aynı hesaba onaylı aktarım tek dosyayı ekler, değişmeyen postalar korunur. Covers R1, R4–R8.
- AE2. Önizlemeden sonra tek yeni mesaj gelir. Site dosyaları dahil hiçbir yayın adımı başlamaz. Covers R5, R6.
- AE3. İlk hedefin anahtarı kayıptır. İkinci hedefe erişim verilmez ve ilk başarı değişmez. Covers R2, R9.
- AE4. Uygun yeni hedefteki ikinci deneme başarıyla sonuçlanır. Deneme silindiğinde ilk kaydın Drive bağlantısı çalışmaya devam eder. Covers R2, R8, R9.

### Scope Boundaries

Bu işlem geçmişteki kopyayı kullanır. Güncel kaynak farklarını eşitleme, otomatik posta birleştirme, üzerine yazma, hedefteki fazlalıkları silme, veritabanı veya DNS işlemleri kapsam dışıdır. Tek tek dosya seçimi, bağımsız kurtarma ihtiyacı doğarsa ayrıca değerlendirilir. Liste yenilendikçe toplu SSH taraması yapılmaz. Kayıt sayısı uygunluk kanıtı sağlamaz.

#### Deferred to Follow-Up Work

Hedef seçmeden yedek alma, bağımsız anahtar saklama ve Yedekler ekranı için ayrı [kaynak yedekleme planı](2026-12-11-1236-feat-source-backup-restore-plan.md) vardır. Bu çalışma o planın uygulanmasına bağlı değildir.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **Arşiv ve deneme kimliklerini ayır.** Yeni `job-*.json` kaydı `kind=replay`, özgün `origin_job_id`, yeni `id`, değişmez hedef, kanıt, durum sürümü ve UTC zamanlarını taşır. Türsüz kayıtlar mevcut akışta kalır. Bir tekrar satırı üzerinden ilk kayda dönülür. İç içe deneme oluşturulmaz. Yerel dosyalar ve uzak çalışma dizinleri denemeye aittir. Arşiv tanımlayıcısı ve şifreli manifest ilk kimliğe göre doğrulanır. R8, R9. (session-settled: user-approved — create a new attempt over resetting the original to retain its verified outcome)
- KTD2. **Yedeği bağımsız kanıtla eşleştir.** Yetkili üst klasörden kayıtlı alt klasöre kadar Drive kimliklerini, ebeveynleri, adları, türleri ve çöp durumunu doğrula. [Tüm sayfalarda](https://developers.google.com/workspace/drive/api/reference/rest/v3/files/list) tek doğrudan `archive.json` ve `payload.tar.gpg` ara. Eksik arama, kısayol, çelişen `backup.json` veya mükerrer nesnede dur. İlk kaydın `last_status.source.archive_sha256` ve `encrypted_bytes` değerlerini kullan. Eksikler için yalnız doğrulanmış ilk hedefin özgün iş dizininde kalan `archive.json` ile tamamlanma kanıtını birlikte kabul et. Kanıtlar çelişirse veya yalnız Drive beyanı varsa dur. Nesne kimliklerini, [sürümleri ve boyutu](https://developers.google.com/workspace/drive/api/reference/rest/v3/files) sabitle. Varsa Drive SHA-256 değerini karşılaştır. Her indiren işçi [kimlikle indirdiği](https://developers.google.com/workspace/drive/api/guides/manage-downloads) içeriğin tam boyutunu ve SHA-256 değerini açmadan önce kontrol eder.
- KTD3. **İlk hedef özel anahtarı tutar.** Aynı hesapta özgün dizinin güvenli yolunu, sahibini ve `key-ready.json` parmak izini doğrula. Özgün GPG alanıyla yeni dizine aç. Anahtarın bir günlük üretim süresi tek başına ret gerekçesi olamaz. Gerçek çözme sonucu, GPG çıkış durumu ve manifest belirleyicidir. Anahtar yenilenmez. R1, R2. (session-settled: user-approved — allow alternate destinations only with verified original key access because the Drive archive alone cannot recover the data)
- KTD4. **Farklı hesaba yalnız arşive özgü erişim ver.** Her iki hedefte KTD2 uygulanır. Yeni hedefin geçici açık anahtarı doğrulanmış SSH kanalıyla ilk hedefe gider. İlk hedef yalnız doğrulanmış arşivin oturum anahtarını alır. Bu anahtarı deneme, alıcı parmak izi ve arşiv özetiyle birlikte alıcı için şifreler. Panel yalnız kapalı zarfı iletir. Alıcı bağları kontrol eder ve anahtarı anonim borudan GPG'ye verir. İlk hedefte `--show-only-session-key`, alıcıda `--override-session-key-fd` ve güvenli durum çıktısı desteği çalışma anında sınanır. Destek yoksa farklı hedef kapalı kalır. [GnuPG seçenekleri](https://gnupg.org/documentation/manuals/gnupg/GPG-Esoteric-Options.html) ve [sürüm notları](https://dev.gnupg.org/T7189.html). Anahtar çıktısı bellekte ayrıştırılır, `decryption.log` dahil hiçbir kayda düşmez. Geçici alıcı anahtarı işlem sonunda veya kesinti sonrası ilk uzlaşmada temizlenir.
- KTD5. **Postayı iki yönde denetle.** R5, R6 için kutu ve kota sorgularından sonra hedefin tamamını tara. Arşivdeki yolları gezen `publication_plan` hedefe özgü mesajları kaçırabilir. Boş posta alanı ve içeriği kanıtlanmış eş kopya kabul edilir. Dolu ve kısmi depoda birleştirme yapılmaz. Maildir mesajlarını yol ve özetle, mdbox veri ve haritalarını birlikte doğrula. Fazladan kutu, farklı ileti veya sınıflandırılamayan değişiklik engeldir. Yalnız yeniden üretilebilir olduğu kanıtlanan geçici indeksleri ayır. Mevcut hesap kimliği ve parola çakışma denetimleri korunur. (session-settled: user-approved — block publication over merging because new mail may exist only on the destination)
- KTD6. **Onayı tam değişiklik listesine bağla.** Özet deneme sürümü, SSH sunucu kimliği, hesap, arşiv sürümü, kapsam, hedef yolların varlık, tür, izin ve içerik bilgileri ile posta, biçim ve kota planını kapsar. Ekrandaki ilk 100 çakışma özeti belirlemez. Onay öncesi Drive eşlemesini yenile. İşçi hesap kilidi altında hazırlığı, hedef özetini, kapasiteyi ve onay kimliğini ilk mutasyondan önce tekrar doğrular. Değişiklik eski onayı geçersiz kılar. Yeniden kontrol ve yeni onay gerekir.

### High-Level Technical Design

**Bileşenler ve veri akışı**

```mermaid
flowchart TB
 O[Operatör] --> P[Panel ve yerel geçmiş]
 P -->|SSH kontrol| A[İlk hedef]
 P -->|SSH kontrol| B[Farklı hedef seçilmişse]
 P -->|Kimlik ve sürüm| D[Yetkili Drive klasörü]
 D -->|Şifreli arşiv| A
 D -->|Aynı şifreli arşiv| B
 A -->|Kapalı zarf| P
 P -->|Kapalı zarf| B
```

**Hazırlık ve yayın protokolü**

```mermaid
sequenceDiagram
 actor O as Operatör
 participant P as Panel
 participant H as Seçilen hedef
 O->>P: Hesabı doğrula ve hazırlığı onayla
 P->>H: Deneme ve sabit arşiv bilgileri
 H->>H: İndir, doğrula, özel dizine aç
 H-->>P: Plan özeti ve engeller
 P-->>O: Değişiklik önizlemesi
 O->>P: Güncel planı onayla
 P->>H: Doğrulanmış yayın isteği
 H->>H: Kilitle ve yeniden karşılaştır
 alt Engeller yok
 H->>H: Eksikleri ekle ve doğrula
 else Fark var
 H-->>P: Yayın başlamadı
 end
 H-->>P: Denemeye ait kalıcı sonuç
```

**Durum geçişleri**

```mermaid
stateDiagram-v2
 [*] --> preparing
 preparing --> awaiting_approval
 preparing --> blocked
 awaiting_approval --> publishing
 preparing --> stopping
 awaiting_approval --> stopping
 publishing --> stopping
 stopping --> stopped: Tüm işçiler durdu ve yazım yok
 stopping --> verification_required: Kısmi yazım
 publishing --> reconciling: Yanıt kayıp
 reconciling --> publishing: İşçi hâlâ çalışıyor
 reconciling --> complete: Doğrulanmış bitiş
 reconciling --> verification_required: Yazım var ve sonuç eksik
 reconciling --> blocked: Yazım başlamadı ve işçiler durdu
 publishing --> blocked: Yazım öncesi fark
 publishing --> verification_required: Kısmi yazım veya eksik kanıt
 publishing --> complete: Tüm kontroller geçti
 verification_required --> complete: Yeniden doğrulama geçti
 verification_required --> failed: Kısmi sonuç kesinleşti ve inceleme kapandı
 blocked --> preparing: Güvenli yeniden kontrol
```

**Karar tablosu ve veri yaşam döngüsü**

| Durum | İşçi davranışı | Operatöre sonuç |
|---|---|---|
| İlk hedef, erişilebilir anahtar | KTD3 ile açar | Önizleme |
| Farklı hedef, iki uygun işçi | KTD4 ile açar | Önizleme |
| Kanıt, anahtar veya yetki eksik | Yayını engeller | Eksik koşul |
| Hedef eş ve ekleme yok | Dosya yazmadan doğrular | Doğrulama sonucu ve sıfır ekleme |
| Yeni posta veya dosya çakışması | KTD5–KTD6 ile durur | Gerekçe ve yeniden kontrol |
| İstek yanıtı kayıp | İşçi durumu ve son kayıt okunur | Sonuç kesinleşene kadar hedef ayrılmış kalır |
| İptal veya doğrulanmış başarı | Denemeye ait geçici alanı temizler | Sonuçtan ayrı temizlik durumu |

**API ve kayıt sahipliği**

| İşlem | Kimlik | Etki |
|---|---|---|
| Geçmiş listeleme | İlk kayıt ve denemeler | Yerel özet, eylem izinleri, uzak çağrı yok |
| Hazırlama | İlk kayıt ve benzersiz istek | Tek bağlı deneme ve hedef rezervasyonu |
| Durum, dosyalar, yeniden bağlanma | Deneme | İşçi sonucunu ve deneme envanterini okur |
| Onay, durdurma, yeniden kontrol | Deneme ve durum sürümü | Geçerli aşamaya bağlı tek geçiş |
| Temizleme, silme | Deneme | KTD1 sınırında işlem |

### System-Wide Impact

- **Erişim.** Güvenilmiş SSH kimliklerini, kullanıcıyı ve portu her bağlantıda doğrula. Çevrimdışı kaynak için kayıtlı adres ve portu `app/known_hosts` üzerinden güvenilir anahtarlarla eşleştir. Hedef rezervasyonunda adresin yanında sunucu anahtarı ve kullanıcıyı karşılaştırarak aynı hesabın diğer adreslerini de kapsa. İlk kaynakla aynı hesabı veya kimliği belirsiz hedefi reddet. İlk hedef ve yeni hedef eşleşiyorsa aynı hesap yolunu kullan. Şifreleri deneme ve rol ile ilişkilendir, kayıp anahtar veya kayıt için yeniden giriş sun. İlk kaydın saklanan bağlantısını değiştirme.
- **Drive yetkisi.** [drive.file](https://developers.google.com/workspace/drive/api/guides/api-specific-auth) tek nesneyle sınırlı değildir. R3 ekranında bu riski ve farklı hedefte iki indirmeyi bildir. Yalnız onaylanan güvenilir hesaplara kısa ömürlü erişimi SSH standart girdisinden belleğe ver. Yenileme yetkisi panelde kalır. Süre aşımında dur, kimlik ve sürümü yeniden doğrulayarak indirmeyi tekrarla. Önceden verilmiş uzak yetkiler bu değişiklikle iptal edilmez.
- **Kesinti ve eşzamanlılık.** Panelde `PROBE_LOCK` altında oluşturma, silme ve hedef kabulünü sırala. Çalışan, onay bekleyen ve sonucu belirsiz denemeleri diskten de değerlendir. Doğrudan işler ve teknik yayın rotası aynı kurala tabidir. Gecikmiş yanıtın yeni durumu ezmesini sürüm kontrolüyle önle. Uzak `worker.lock` ve `publication.lock` yanında deneme ve onay kimliğine bağlı kalıcı yazım başlangıcı ve sonuç kaydı kullan. Yarım yayını otomatik tekrarlama.
- **Canlı posta.** Uygulama kilidi dışarıdan teslimatı durdurmaz. Operatör yayın boyunca posta teslimi ve diğer yazmaları durdurduğunu onaylar. Bu sağlanamıyorsa yayın kapalıdır. Yazım başladıktan sonra fark tespit edilirse kalan işlemler durur, yapılanlar kaydedilir. Otomatik geri alma yoktur.

### Alternative Approaches Considered

Mevcut `retry` yolunu açmak eski sonucu ve deneme dizinini yeniden kullanır. `receive_archive` ayrıca hazırlık sonrasında doğrudan yayınlar. Bu nedenle yeni akış yalnız alt düzey doğrulamaları paylaşır. Özel anahtarı başka hesaba kopyalamak kalıcı erişimi genişletir. KTD4 desteği olmayan sunucuda bu yöntem yedek seçenek olarak sunulmaz.

---

## Implementation Units

### U1. Deneme kaydı ve geçmiş koruması

**Amaç ve kapsam.** KTD1 ile R8–R10 için kalıcı sahipliği kur. Bağımlılık yok.

**Dosyalar.** `app/main.py`, `app/connection_store.py`, `tests/test_transfers.py`.

**Yaklaşım.** Önce `saved_jobs`, `persist_job`, `admit_target` ve `delete_transfer` davranışını testlerle sabitle. Deneme türü, aşama doğrulama, istek tekilleştirme ve rol bazlı bağlantı kayıtlarını ekle. Bağlı deneme varken ilk kaydın silinmesini ve başarı kanıtının tekrar yazılmasını engelle. Deneme silerken `trash_transfer_backup` çağırma. Eski başlatma, yayınlama, izleme ve bakım yollarında tür ayrımını sunucu tarafında uygula.

**Testler**

- Aynı istek iki kez gelirse tek kimlik döner. Aynı hedefe iki farklı adresle yarışan isteklerden yalnız biri kabul edilir.
- Deneme oluşturmayla ilk kaydı silme yarışırsa sahipsiz kayıt oluşmaz.
- İki denemeden biri silindiğinde ortak klasör ve diğer kayıt kalır.
- Panel yeniden açıldığında eski ve yeni satırlar okunur. Geçici `CREDENTIAL_KEY_DIR` ile yazılan şifreli dosya bellek temizlendikten sonra yalnız doğru deneme ve rol için açılır. Silme yalnız o denemenin dosyasını kaldırır.

**Doğrulama.** Geçici yerel depoda R8 ve R9 kanıtlanır. Uzak silme sınırı taklit edilir.

### U2. İlk hedefte yedeği hazırlama

**Amaç ve kapsam.** U1 sonrasında R1–R4 ve R10 için ilk hedefte yedeği güvenle aç.

**Dosyalar.** `app/main.py`, `app/drive_control.py`, `app/jobs.py`, `app/drive_worker.py`, `tests/test_transfers.py`, `tests/test_worker_control.py`. Yeni test ortamı `tests/Dockerfile.gpg` ve `tests/integration/replay_gpg.py` ile kurulur.

**Yaklaşım.** Mevcut `validate_drive` ve SSH kontrollerinden sonra KTD2–KTD3 uygulanır. `prepare` içindeki iki uç zorunluluğunu tekrar akışına taşıma. İndirme ve açma öncesinde disk, kota ve inode hesabını yap. `stage_archive`, `staged_manifest`, `verify_staging` ve temizlikte beklenen arşiv kimliğini güvenilir kayıttan çöz. Yol, bağ, tür ve dosya özeti kontrollerini koru. Özgün dizine yeni işçi kurma.

**Testler**

- Kaynak çevrimdışı ve ilk geçici kopya silinmişken yeni hazırlık başarılı olur. Otomatik yayın ve yükleme çağrısı yoktur.
- Yerel özet eksikken ilk hedefin tutarlı kanıtı kabul edilir. Yalnız Drive tanımlayıcısı varsa işlem durur.
- İkinci sayfadaki mükerrer nesne, yanlış ebeveyn, değişmiş sürüm ve yanlış arşiv özeti ayrı ayrı engellenir.
- Kayıp anahtar, sahte manifest, dizin dışına çıkan bağ ve yetersiz inode nihai alana dokunmaz.
- Süresi dolan erişimde yeniden deneme sırları hata metnine taşımaz.

**Doğrulama.** Yapay Drive yanıtlarıyla nesne seçimi, geçici GPG alanında gerçek şifreli örnekle dosya bütünlüğü doğrulanır. Gerçek Drive erişimi sınanmaz.

### U3. Önizleme ve posta güvenliği

**Amaç ve kapsam.** U2 sonrasında R5–R7 için yazma öncesi karar üret.

**Dosyalar.** `app/drive_worker.py`, `app/jobs.py`, `tests/test_worker_control.py`.

**Yaklaşım.** `mailbox_plan`, `publication_plan` ve `publish` içindeki önkoşulları KTD5–KTD6 için tek hesaplamada birleştir. Hedefteki güncel sınırları uygula. Yeni kota için kullanım kanıtı eksikse engelle. Biçim değişimi yalnız kanıtlanmış boş hedefte mevcut yedekleme kuralıyla önizlemeye girer. Posta sorgusunun indeks değiştirebildiğini mevcut arşiv testinden hareketle sınamaya dahil et.

**Testler**

- Covers AE2. Yeni Maildir iletisi son kontrolde belirdiğinde site yazımı, biçim değişikliği ve kutu oluşturma sayısı sıfırdır.
- Eşit sayıda farklı içerik, değişen mdbox haritası veya fazladan kutu yayın izni vermez.
- Doğrulanmış aynı posta deposunda geçici indeks yenilenince gerçek mesajlar korunur.
- Yeni kota sınırına sığmayan kullanım ve onay sonrası azalan alan işlemi durdurur.
- Görünen ilk 100 yol dışında değişiklik plan özetini değiştirir.

**Doğrulama.** Geçici hedef dizininde dosya karşılaştırması gerçektir. cPanel mutasyonları testlerde izlenir, canlı teslimat varsayılmaz.

### U4. Onay, yayın ve kesintiden dönüş

**Amaç ve kapsam.** U1–U3 sonrasında aynı hedefte R4–R10 akışını tamamla.

**Dosyalar.** `app/main.py`, `app/jobs.py`, `app/drive_worker.py`, `tests/test_transfers.py`, `tests/test_worker_control.py`.

**Yaklaşım**

1. API tablosundaki işlemleri mevcut Host, Origin ve CSRF koruması altında deneme durumuna bağla. `publish_migration` üzerinden KTD6 atlanamaz.
2. `monitor_transfer` ve `verify_mail` içinden yalnız hedefe uygun kısımları paylaş. İlk başarılı doğrulamadaki kaynak ve hedef kutu, klasör, sayı ve boyut eşleşmesini denemeye sabitle. Bunlar aktarım sonrası ölçümdür. Tek başına arşiv içeriğini kanıtlamaz. Yayın öncesi eksik veya tutarsız tarihsel posta kanıtında dur. Yayın sonrası manifest doğrulamasıyla birlikte hedef posta sonuçlarını bu referansla karşılaştır.
3. Durdurma veya bağlantı kaybında bütün ilgili işçileri sorgula. Yazım durumu belirsizse rezervasyonu koru. İlk hedefteki yardımcı işçiyi de izlemeye dahil et. Tüm rollerin durduğu doğrulanana kadar silmeyi ve rezervasyonun bırakılmasını engelle. Kısmi sonuçta inceleme ve yeniden doğrulama sun. İşçinin durması tek başına rezervasyonu kaldırmaz. Tüm işçiler durduğunda, yazım yapılmadığı veya doğrulamanın geçtiği kanıtlanırsa rezervasyonu bırak. Kısmi yazımda önce uzak işlem kaydı ile hedefi karşılaştır. Yapılan değişiklikler kesinleşip operatör incelemeyi kapatınca rezervasyonu bırak ve başarısız sonucu koru. Belirsiz sonuçta kapatma ve silme engelli kalır. Temizlik hatasını başarıdan ayrı kaydet. Onay bekleyen işten vazgeçme, hazırlığı güvenle temizleyip durdurur.

**Testler**

- Covers AE1. İlk başarı tarihi sabit kalır. İkinci denemede tüm yollar eşleşirse ekleme sıfırdır.
- Hazırlanmış denemenin hedefini değiştiren istek reddedilir. Yeni denemede önceki onay ve teknik yayın yolu kullanılamaz.
- İşçiler durmuş olsa bile sonucu belirsiz yayında ikinci iş ve silme reddedilir. Kısmi yazımın etkisi doğrulanıp inceleme kapatıldığında yeni iş kabul edilir.
- Onay yanıtı kaybolur ve panel yeniden başlarsa aynı yayın ikinci kez çalışmaz.
- Yarım yayın veya son posta farkında başarı yazılmaz. Doğrulama tekrarlandığında bitiş zamanı değişmez.
- İptal ve temizleme ilk hedefin anahtarını, arşiv tanımlayıcısını veya Drive klasörünü kaldırmaz.

**Doğrulama.** Yerel API, disk kaydı ve işçi sonuçlarının aynı denemeyi gösterdiği kanıtlanır. Ağ kesintisi taklit edilir.

### U5. Farklı hedefe koşullu aktarım

**Amaç ve kapsam.** U4 sonrasında R2–R7 ve R10 için ikinci hesap yolunu ekle.

**Dosyalar.** `app/main.py`, `app/jobs.py`, `app/drive_worker.py`, `tests/test_transfers.py`, `tests/test_worker_control.py`, `tests/integration/replay_gpg.py`.

**Yaklaşım.** KTD4 için ilk hedefte yalnız denemeye ait yardımcı çalışma alanı oluştur. İki tarafta beceri, kimlik ve kapasite kontrolünü hassas erişimden önce tamamla. Zarf alıcısını SSH ile doğrulanmış denemeye sabitle. KTD2 doğrulamasından sonra alıcının KTD5–KTD6 yolunu aynı hedefle paylaşmasını sağla.

**Testler**

- Covers AE3. Anahtar veya GPG desteği eksikken farklı hedefte çözme gerçekleşmez. Aynı hesap seçeneği ayrı değerlendirilir.
- Covers AE4. İki geçici hesap aynı şifreli örneği doğrular. Yalnız onaylı alıcı içeriği açar.
- Değişen alıcı parmak izi, başka arşiv veya başka denemeye ait zarf reddedilir.
- İletim kesintisi ve hata çıktısında ham anahtar bulunmaz. İki çalışma alanı da güvenli temizlenir.

**Doğrulama.** Desteklenen GPG ile iki ayrı anahtar alanında gerçek çözme kanıtlanır. Sahte yetenek yanıtları yalnız ret yolunu sınar.

### U6. Geçmiş ekranı ve operatör kılavuzu

**Amaç ve kapsam.** U4–U5 sonrasında R1–R10 işlemlerini görünür kıl.

**Dosyalar.** `frontend/src/transfers/model.ts`, `frontend/src/transfers/history.tsx`, `frontend/src/transfers/dialogs.tsx`, `frontend/src/transfers/page.tsx`, `tests/frontend.test.cjs`, `README.md`.

**Yaklaşım.** [Nova kılavuzu](../ui-sdk.md) ve `frontend/src/components/ui` içindeki Dialog, Field, AlertDialog, Alert ve Button bileşenlerini kullan. Yedek tarihi bilinmiyorsa ilk aktarımın başlangıcını doğru etiketle. Hazırlık ve yayın izinlerini ayrı göster. R3 onayında özel dizine açılan veriye hedefin erişebileceğini bildir. İlk kayıtta bağlı denemeleri, denemede ilk kaydı göster. Eski **Yedekten devam et** ve **Tekrar dene** anlamlarını koru. README'de iki hedefin koşullarını, posta durdurmayı, silme etkisini ve kesinti sonrası işlemleri açıkla.

**Testler**

- Tamamlanmış kayıtta yeni işlem görünür. Yarım işte eski işlem çalışır.
- Hedef bilgisi eksikse yalnız ilgili hesabın bilgisi istenir. Hazırlık öncesinde hedef seçimi değişirse önceki onay geçersizdir. Hazırlıktan sonra başka hedef için mevcut denemeden güvenle vazgeçilir ve yeni rezervasyonla ayrı deneme açılır. Yeni hedef için hazırlık ve yayın onayları yeniden alınır.
- Hazırlık onayından sonra yayın kendiliğinden başlamaz. Yeni posta uyarısı onay düğmesini kapatır.
- Mobil ve masaüstünde klavyeyle iptal, odak dönüşü, eski yanıt, çift tıklama ve yeniden yükleme sınanır.
- Bağlı denemenin silme metni Drive yedeğinin korunacağını belirtir.

**Doğrulama.** Playwright gerçek Nova arayüzünü taklit edilmiş API ile sınar. Sunucu yetkileri U4–U5 testleriyle doğrulanır.

---

## Verification Contract

| Alan | Kontrol | Geçiş koşulu |
|---|---|---|
| U1–U5 | [README doğrulaması](../../README.md#geliştirme-ve-doğrulama) ile `docker compose build app` ve ağsız `python -m unittest discover -s /tests` | Eski işlerin devam, kota, temizlik ve silme testleri de geçer |
| U2, U5 | `tests/Dockerfile.gpg` ile üretim imajından ayrı, iki GPG seçeneğini destekleyen test imajında ağsız `tests/integration/replay_gpg.py` koşusu. Uygulama ve testler salt okunur bağlanır | Başarılı çözme ve hatalı alıcı kanıtlanır. Uygun GPG bulunmayan koşu bu kanıtı sağlamaz |
| U3, U4 | Yeni posta ve değişen plan örnekleri | İlk cPanel veya dosya yazımından önce durur |
| U6 | Node.js 22 ile `npm --prefix frontend run check` ve `npm --prefix frontend test` | Tipler ve masaüstü, mobil, klavye akışları geçer |
| Tümü | Yapay sırlarla hata yanıtı, kayıt ve günlük incelemesi | Hassas değer ve gerçek hesap verisi yoktur |

Panel gerektiğinde yalnız `docker compose up -d --build --no-deps app` ile çalıştırılır. Gerçek hesap pilotu ayrıca yetkilendirilirse tek seçili yedekle önce aynı hedef değerlendirilir. Diğer işler ve Docker servisleri değişmez.

---

## Definition of Done

- U1–U6 doğrulama sonuçları ve AE1–AE4 kanıtları kaydedilmiştir.
- İlk başarılı aktarım, deneme ve Drive yedeği arasındaki ilişki yeniden başlatma sonrasında da korunur.
- Eski kayıtların uygun veya engelli olma gerekçesi anlaşılır. Doğrulanmamış arşivler hazır gösterilmez.
- Başarısız denemelerden kalan kod, test sırları ve `app/static/sdk` çıktısı değişikliğe dahil edilmez.
