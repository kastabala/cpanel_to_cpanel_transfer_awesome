---
title: "Kaynak yedekleri ve aktarım geçmişi - Plan"
type: feat
date: 2026-12-11
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---

# Kaynak yedekleri ve aktarım geçmişi - Plan

## Goal Capsule

- **Amaç.** Operatör kaynak hesabın yedeğini bugün alabilir, hedefi daha sonra seçebilir ve her başarılı aktarımın ne zaman ve nereye yapıldığını panelde görebilir.
- **Yöntem.** Şifreli Drive arşivi, yerel yedek kataloğu ve her hedef işlemi için ayrı kayıt (KTD1–KTD5).
- **Öncelik.** Onaylanan kullanıcı kapsamı ve `AGENTS.md` uygulamayı yönetir. Gerçek aktarım için operatör onayı gerekir.
- **Teslim.** U1–U5 tek PR kapsamındadır. Uygulamayı gerçekleştiren kişi yerel doğrulamayı tamamlar. Gerçek hesap pilotu, operatörün ayrıca onayladığı hedefte yapılır.

---

## Product Contract

### Summary

**Aktarımı başlat** yanında **Kaynağı yedekle** eylemi ve ana menüde **Yedekler** ekranı eklenir. Operatör hazır bir yedeği açar, hedef hesabı seçer ve ilgili aktarım geçmişini aynı kayıttan izler.

### Problem Frame

Bugünkü aktarım, kaynak ve hedef hesap bilgilerini aynı anda ister. Drive arşivi aktarımın parçası olarak üretilir ve açma anahtarı seçilen hedefte bulunur. Hedef henüz belli değilken kaynağı korumak veya aynı kopyayı başka bir hedefte kullanmak isteyen operatör için bağımsız bir yedek kaydı yoktur.

### Requirements

| Kimlik | Beklenen davranış |
| --- | --- |
| R1 | Operatör yalnız kaynak hesabı ve kapsam içindeki `public_html`, `etc`, `mail` dizinlerinden istediği kapsamı seçerek yedek alır. |
| R2 | Yedek yetkili Drive klasöründe şifreli saklanır. Tamamlanmamış veya bütünlüğü doğrulanamamış yükleme **Hazır** görünmez. |
| R3 | **Yedekler** listesi kaynak hesabı, kapsanan klasörleri, yedek tarihini ve durumunu gösterir. Başarılı aktarımı olmayan yedek **Aktarılmadı** görünür. Başarılı aktarımı olan yedeğin satırında en son başarılı hedef ve tamamlanma tarihi görünür. |
| R4 | Operatör hazır yedeği seçip hedef hesabı girer. Kaynak çevrimdışıyken de seçilen kopya kullanılabilir. Hedefte kapasite, çakışma, dosya bütünlüğü ve geçerli posta kontrolleri korunur. Nihai dizinlere yayınlama operatör onayına bağlıdır. |
| R5 | Her yeni aktarım denemesinin hedefi, başlangıç zamanı, sonucu ve varsa doğrulanmış tamamlanma zamanı kalıcı olarak tutulur. Yeniden bağlanma ve aynı işlemin devamı mevcut kaydı kullanır. |
| R6 | Başarısız, durdurulmuş veya doğrulama bekleyen bir deneme önceki başarı tarihini silmez. Bir denemenin temizliği ortak Drive yedeğini veya geçmişi etkilemez. |
| R7 | Dosya içerikleri kaynak, yetkili Drive klasörü ve hedef arasında gider. Panel kontrol ve metadata ile sınırlıdır. Şifreler, belirteçler ve özel anahtarlar API yanıtlarına, iş kayıtlarına veya günlüklere girmez. Mevcut doğrudan başlatılan Drive aktarımı ve geçmiş kayıtları kendi akışını sürdürür. |

### Acceptance Examples

- AE1. Hedef hesabı olmadan yedek oluşturulduğunda, doğrulanmış kayıt yeniden yüklemede **Hazır** ve **Aktarılmadı** görünür.
- AE2. Kaynak çevrimdışıyken yedek A hedefine başarıyla aktarılır. Sonraki B denemesi engellendiğinde geçmişte iki sonuç, özet satırında A ve ilk tamamlanma zamanı görünür.
- AE3. Aynı yedek daha sonra B hedefine başarıyla aktarılır. İki başarı tarihi geçmişte kalır ve özet satırı B'yi gösterir. Durum sorgusu veya temizlik tarihlerde değişiklik yapmaz.
- AE4. Drive nesnesi kayıpsa, anahtar açılamıyorsa ya da hedef dosyaları onaydan sonra değişirse panel nedeni gösterir. Nihai hedefe yayınlama başlamaz ve geçmiş saklanır.

### Scope Boundaries

Yeni yedek kataloğunun kapsamı bu özellikten oluşturulan kaynak yedekleridir. Zamanlanmış yedekleme, saklama süresi politikası, yedek silme veya içe aktarma işlemi ve tam cPanel hesabı, veritabanı ya da DNS yedeklemesi bu işin dışındadır.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **Kalıcı yedek kimliği ve ayrı hedef denemesi.** Katalog, mevcut `job-*.json` taramasından ayrı sürümlü `backup-*.json` kayıtları kullanır. Yeni aktarım denemesi ayrı iş kimliğiyle `job-*.json` içinde türü ve `backup_id` ile işaretlenir, kaynak kimliğini yedekten okur ve yalnız hedef bağlantısını saklar. Arşiv kimliği her denemenin geçici iş kimliğinden ayrıdır. Özet ve geçmiş aynı deneme kayıtlarından türetilir. Eski türsüz kayıtlar mevcut iki uçlu iş olarak okunur. `app/main.py` içindeki mevcut yükleme ve izleme rotaları tür denetimiyle doğru işleyiciye yönlenir.
- KTD2. **Yedek başına OpenPGP anahtarı.** Panel, kısıtlı geçici GPG alanında hedefe bağlı olmayan bir anahtar üretir. Uzak GPG sürümleriyle uyumlu standart OpenPGP biçiminde dışa aktarılan özel anahtar, başlatmadan önce kimliği `backup_id` ile doğrulanan ayrı bir şifreli yerel kayda yazılır. `app/connection_store.py` atomik yazma ve ayrı `credential-key` birimi desenini sağlar. Kaynak yalnız açık anahtarı alır. Onaylı hedefte, indirilen arşiv doğrulandıktan sonra, özel anahtar parmak izi doğrulanarak SSH stdin üzerinden yalnız o denemeye ait 0700 anahtar alanına verilir. Anahtar alanı çözme sonrasında ve hata/durdurma yolunda temizlenir. Kesinti sonrası yeniden bağlanma sahipsiz geçici alanı doğrulayıp temizler. GPG mevcut şifreli tar biçimini ve uzak çözme akışını kullanmaya imkân verir. Yedek anahtarının geçerliliği aktarım zamanına bağlanmaz. Yerel kurulumun iki kalıcı birimi korunur. [GnuPG işlem belgeleri](https://gnupg.org/documentation/manuals/gnupg/Operational-GPG-Commands.html)
- KTD3. **Hazır durumu doğrulanmış Drive yüklemesine dayanır.** Yedek klasörü `drive.file` kapsamındaki yetkili alt klasörde oluşturulur. Mevcut şifreli yükleme ve en son arşiv tanımlayıcısını yayımlama deseni kullanılır. Kaynak SHA-256 ve boyutu, benzersiz Drive klasörü ve arşiv nesnesi kimlikleriyle katalogda sabitlenir. Drive üst klasörü, nesne kimliği, boyutu, silinme durumu ve varsa Drive SHA-256 alanı karşılaştırılır. Drive özeti yoksa kaynak işçisi aynı nesne kimliğine ait şifreli içeriği akış halinde okuyup SHA-256 doğrular ve sonucu nesne sürümüyle kaydeder. Birden fazla aynı adlı nesne varsa kimliği kesinleşene kadar yükleme hazır sayılmaz. Hedef indirdiği arşivde her durumda aynı SHA-256'yı ve şifreli manifest kimliğini doğrular. Yerel anahtar tekrar okunabiliyorsa kayıt **Hazır** olur. [Drive dosya alanları](https://developers.google.com/workspace/drive/api/reference/rest/v3/files)
- KTD4. **Hedefte hazırlık ve yayınlama iki ayrı adımdır.** Yeni akış mevcut indirme ve açma yordamlarıyla hazırlık yapar. Mevcut yayınlama yordamını onaydan sonra ayrı çalıştırır. Hedef hesabı ve seçilen yedeği operatör onayladıktan sonra dosyalar özel hazırlık alanına alınır. Panel doğrulanmış envanteri ve çakışmaları gösterir. Yayınlama onayı kayıtlı hedef host/port/kullanıcıya, sabit arşiv kimliği ve özetine, hedef işçisinin tam plan için ürettiği özete bağlanır. Özet, etkilenen her hedef yolun varlık, tür ve içerik kimliğini, posta biçimi değişikliklerini, ilgili posta kutularını ve kota önkoşullarını kapsar. Kullanıcıya gösterilen toplamlar ve kısaltılmış çakışma listesi görüntüleme içindir. Hedef işçisi ilk dosya veya cPanel yazımından önce, hesap kilidi altında tam özeti ve kapasiteyi yeniden doğrular. İşin kendi doğrulanmış yayın adımlarının dışında kalan değişiklikler yeni onay ister. Arşiv hazırlığında kaynak hesap kimliği kaydedilir ve aynı hesap denetimi hedefin doğrulanmış kimliğiyle yapılır.
- KTD5. **Geçmiş saati ve posta kanıtı.** Başlangıç ve bitiş UTC olarak saklanır. `completed_at`, dosya yayını ve kapsam dahilindeki posta doğrulaması tamamlandıktan sonra, başarı durumu ile aynı atomik kayıtta bir kez yazılır. Kesintiden sonra uzakta kalıcı olarak kaydedilmiş doğrulanmış sonuç varsa onun zamanı, aksi durumda panelin ilk doğrulama zamanı kullanılır. `updated_at` sorgu ve temizlik sırasında değişebilir. Kaynak posta sayıları, klasörler, boyutlar ve gerekli kota bilgileri arşiv anında ölçülür ve kalıcı olarak yalnız şifreli manifestte tutulur. Hedefe özgü kota planı her denemede güncel hedef verileriyle yeniden hesaplanır. Posta sonucu kaynağa tekrar bağlanmadan değerlendirilir.

### High-Level Technical Design

```mermaid
sequenceDiagram
    actor O as Operatör
    participant P as Yerel panel ve katalog
    participant S as Kaynak işçi
    participant D as Yetkili Google Drive
    participant H as Hedef işçi
    O->>P: Kaynağı yedekle
    P->>S: Yedek kimliği ve açık anahtar
    S->>D: Şifreli arşiv ve tanımlayıcı
    P->>D: Yükleme kimliği ve bütünlük kanıtı
    P-->>O: Hazır ve Aktarılmadı
    O->>P: Yedeği ve hedefi seç, hazırlığı onayla
    P->>H: Deneme kimliği ve sabit arşiv bilgisi
    H->>D: Arşivi hedefe indir
    P->>H: Doğrulanan denemeye özel anahtar
    H-->>P: Hazırlık ve çakışma planı
    O->>P: Hedefe yayınlamayı onayla
    P->>H: Onaylanan planı uygula ve doğrula
    P-->>O: Deneme sonucu ve doğrulanmış tamamlanma tarihi
```

Yedek **Hazırlanıyor → Yükleniyor → Hazır** sırasını izler. Engellenen veya durdurulan işte kayıt ve gerçek neden görünür. Hazır bir yedeğin erişim hatası, eski başarı kayıtları korunarak ayrıca gösterilir.

Aktarım denemesi **Hazırlanıyor → Onay bekliyor → Aktarılıyor → Dosyalar doğrulandı → Tamamlandı** sırasını izler. Posta kanıtı eksikse **Doğrulama gerekli** görünür. Bağlantı koptuğunda panel aynı iş kimliğini uzakta doğrular. Dosyalar hedefe kısmen yazılmışsa durum ve devam olanağı mevcut yayın kayıtlarına dayanır.

### Open Questions

- **Uygulama öncesi Drive erişimi.** Mevcut aktarım hazırlığı yenilenebilir OAuth yetkisini uzak işçiye verir. Ortak yedek kataloğuna erişecek yeni işçiler için öneri, yenileme yetkisini panelde tutmak ve yalnız kısa ömürlü erişim kullanmaktır. Uzun yüklemelerde aynı işten güvenli devam ve mevcut yeniden kullanılabilir Drive yetkilerinin katalog üzerindeki etkisi, gerçek Drive verisi kullanılmadan önce doğrulanmalıdır. [Drive yetki kapsamları](https://developers.google.com/workspace/drive/api/guides/api-specific-auth)

### System-Wide Impact

Mevcut `app/main.py` yerel Host/Origin ve CSRF koruması yeni yazma rotalarını kapsar. Panel hedef için hazırlık başlangıcından yayınlama veya durdurma sonuna kadar bir denemeye yer ayırır. Aynı hedefte çalışan doğrudan bir aktarım bu işlemi, bu işlem de yeni doğrudan aktarımı engeller. Uzak işçi hesap kilidi ve yayın kayıtları eşzamanlı işlemlerdeki son kontroldür. Hazırlık veya yayınlama sonucu belirsizse denemeyi yeniden bağlanarak kontrol etmek gerekir.

### Risks & Dependencies

- **Yerel kurtarma.** `settings` kataloğu ve şifreli kayıtları, `credential-key` bunları açan anahtarı tutar. README iki birimin ayrı ve güvenli saklanmasını, geri yükleme denemesini ve anahtar kaybı durumundaki mesajı açıklar. Yalnız Drive arşiviyle yeni kurulumda kurtarma bu planın kapsamı dışındadır.
- **Drive erişimi.** Katalog Drive bağlantısı kapalıyken de okunur. Yeniden bağlanma için **Teknik ayarlar** kullanılır ve arşivin kayıtlı klasörü doğrulanır. Taşınmış, erişilemeyen veya değişmiş arşiv yazmayı engeller.
- **Canlı posta.** Hareketli kaynakta posta kanıtı tutarsız olabilir. Bu durumda yedekte durum görünür ve dosya başarısından posta başarısı türetilmez. Desteklenen Maildir ve mdbox yolları ayrı doğrulanır.

---

## Implementation Units

### U1. Yedek ve deneme kayitlari

- **Goal.** Yedek ve hedef denemesi kimliklerini ayırmak ve yeniden başlatmada tutarlı geçmiş sağlamak.
- **Requirements.** R3, R5–R7. **Dependencies.** Yok.
- **Files.** `app/main.py`, yeni `app/backup_store.py`, `app/connection_store.py`, `tests/test_transfers.py`.
- **Approach.** KTD1 ve KTD5'i uygula. İzinli alanlardan açık liste özetini ve deneme geçmişini üret. Yerel kayıt yazımı ve hedefe iş kabulünü mevcut kilitler altında yap. Aynı gönderim kimliğini aynı kayıtla eşleştir. Farklı iş girdileriyle aynı gönderim kimliğini reddet. Yedek oluşturma zamanı, kaynak işçinin tamamladığı arşivin UTC zamanı ve kullanılabilirlik durumu bağımsız kaydedilir. Kaynak yedek işi ve hedef denemesi kendi kimliğine göre yeniden bağlanır. Yedekten aktarım denemelerinde silme eylemi/API yolu kapalıdır. Geçici hedef temizliği yalnız deneme dosyalarını etkiler.
- **Patterns to follow.** `persist_job`, `saved_jobs`, `admit_target` ve şifreli bağlantı kaydı.
- **Test scenarios.** İki uçlu eski kayıtlar okunur. Aynı gönderim iki kez geldiğinde tek kayıt vardır. Bir başarı ve bir başarısız deneme aynı `backup_id` altında görünür. Durum güncellemesi ve temizlik başarı tarihini değiştirmez. Eski silme rotası ortak arşive erişmez.
- **Verification.** Yerel veri birimi tekrar açıldığında özet ve geçmiş aynı sonuçları verir.

### U2. Kaynak yedegini olusturma

- **Goal.** Hedef bilgisi olmadan şifreli, yeniden kullanılabilir arşiv oluşturmak.
- **Requirements.** R1–R2, R7. **Dependencies.** U1.
- **Files.** `Dockerfile`, `app/main.py`, `app/jobs.py`, `app/drive_worker.py`, `app/connection_store.py`, `tests/test_transfers.py`, `tests/test_worker_control.py`.
- **Approach.** Kaynak ve izinli klasörleri kabul eden yedek oluşturma rotasını, yerel katalog sorgusunu ve tek uçlu durum/yeniden bağlanma akışını kur. İstemciye sadece iş kimliğini ve görüntülenebilir alanları döndür. KTD2–KTD3'ü uygula. Uzak işçi mevcut kapsam, kota, tarama, değişen kaynak, SHA-256 ve yükleme kontrollerini kullanır. Kaynakta, hedef açıcıyla aynı manifest boyutu ve taşınabilir sembolik bağ sınırları uygulanır. Mutlak veya seçilen dizinlerin dışına çıkan bağ, ya da alıcının okuyamayacağı boyutta manifest varsa kayıt hazır olarak yayımlanmaz ve sebebi gösterilir. Şifreli anahtar kaydı doğrulanmadan arşiv başlatılmaz. Uzak iş aynı kimlikle bulunur. Kontrol bağlantısı yükleme tamamlandıktan sonra kesilirse kayıt, kaydedilmiş doğrulama kanıtı ve doğrulanabilir Drive kimlikleriyle uzlaştırılır. Kanıt yetersizse **Hazır** aşaması bekler. Posta seçiliyse U4’te kullanılacak posta kanıtını sürümlü şifreli manifeste ekle. İlk ölçümü manifestten önce al ve ikinci ölçümü arşiv yazıldıktan sonra karşılaştır. Değişen ölçümde kaynak değişimi tekrar yolunu kullan. Ölçüm alınamıyorsa kanıtın eksik olduğunu arşivde belirt. İlk ölçüm eklenmiş ama ikinci ölçüm alınamamışsa bu arşivi yayımlama ve ölçümsüz yeniden arşivlemeden veya güvenilir ikinci ölçümden önce hazır işaretleme.
- **Patterns to follow.** `jobs.launch`, `archive_once`, `send_archive` ve `validate_drive`.
- **Test scenarios.** Covers AE1. Hedefe sıfır çağrıyla yedek alınır. Kısmi yükleme, yanlış üst klasör, eksik nesne özeti ve eksik anahtar ayrı ayrı denenir. Eksik özet durumunda uzaktan doğrulanmış SHA-256 gerekir. İşçi kesinti sonrası aynı kimlikle bulunur. Boyut sınırını geçen manifest ve mutlak sembolik bağ kaynakta bloke edilir. Geçerli bağıl bağ ve sınır içindeki manifest hedefte okunur. Anahtar uzun süre sonra açılabilir ve hassas alanlar yanıt veya kayıtlara girmez.
- **Verification.** Sahte kaynak/Drive akışı ve sentetik GPG arşivi birlikte yedek hazır olma şartlarını gösterir. Kısıtlı konteynerde geçici anahtar alanının çalıştığı kanıtlanır.

### U3. Hedefte hazirlik ve onayli yayinlama

- **Goal.** Arşivi seçilen hedefte açmak ve doğrulanan hedef planına bağlı onayla yayınlamak.
- **Requirements.** R2, R4, R6–R7. **Dependencies.** U1–U2.
- **Files.** `app/main.py`, `app/jobs.py`, `app/drive_worker.py`, `tests/test_transfers.py`, `tests/test_worker_control.py`.
- **Approach.** KTD2–KTD4'ü uygula. Hedefe hazırlık, yayınlama, durum, durdurma ve mevcut denemeye yeniden bağlanma için kayıt türüne bağlı yollar sağla. Arşivi doğrulanmış Drive kimliği ve sabit tanımlayıcıyla aç. Arşiv kimliği ve hedef deneme iş alanı ayrımını manifest, yayınlama ve temizlikte koru. İşçi durduğunda aynı deneme kimliğini koru. Doğrulanmamış hazırlığı yalnız ilgili işin özel alanında yeniden oluştur. Yarım yayında kalıcı iş kayıtlarıyla doğrulanan yazımları tamamlanmış kabul et ve kalan hedef önkoşullarını onaylanan planla karşılaştır. Sahipliği belirsiz yazım veya başka bir değişiklik varsa yeni inceleme ve onay iste. Hazırlık sırasında güncel hedef kotası ve doğrulanmış içerikten posta kota planını çıkar. Yalnız `mail` seçilmişse arşivdeki posta kutularının uyumlu hedef kutularında zaten var olduğunu doğrula. Eşleşme kanıtlanamazsa yayını engelle. Bu kapsam hedefte hesap oluşturmaz ve `etc` ya da parola özetlerine yazmaz. U4 doğrulaması tamamlanana kadar posta içeren işte başarı tarihi yazılmaz.
- **Patterns to follow.** `stage_archive`, `verify_staging`, `publication_plan`, `publish` ve uzak işçi kilidi.
- **Test scenarios.** Covers AE4. Çevrimdışı kaynak, arşivin farklı iş kimliğinde açılması, farklı Drive nesnesi veya SHA-256, yanlış anahtar, yetersiz kota/inode, çakışma, aynı hedefte eşzamanlı iki iş ve hazırlıktan sonra değişen hedef sınanır. Onaysız çağrı ve onaydan sonra aynı çakışma listesiyle değişen dosya veya posta biçimi nihai yazım başlatmaz. Uyumlu hedef kutularıyla yalnız `mail` yayını çalışır. Eksik veya uyumsuz kutuda yazım durur. Hazırlık ve kısmi yayında kesinti testleri aynı kayıttan devamı ve dış değişiklikte yeniden onayı doğrular. Ortak yedek ile diğer denemelerin dosyaları korunur.
- **Verification.** Aynı arşivin iki farklı sentetik hedefte ayrı deneme alanlarıyla açılabildiği ve onay sınırının çalıştığı gösterilir.

### U4. Yedek anindaki posta kaniti

- **Goal.** Posta ve kota kararlarını yedekteki veriye dayandırmak ve tamamlanma tarihini doğru kaydetmek.
- **Requirements.** R4–R7. **Dependencies.** U2–U3.
- **Files.** `app/drive_worker.py`, `app/jobs.py`, `app/main.py`, `tests/test_transfers.py`, `tests/test_worker_control.py`.
- **Approach.** U2’nin şifreli manifeste eklediği klasör bazında posta sayısı, mantıksal boyut ve kaynak kota kanıtını, U3’ün doğruladığı hedef hazırlığıyla kullan. Hedefte açılan posta kanıtına yalnız denemenin kısıtlı hazırlık alanında eriş. Kanıtı API ya da genel iş kaydına kopyalama ve deneme temizliğine dahil et. Maildir/mdbox ve mevcut hedef postalarını koruma kontrollerini kullan. Yedeklenen posta klasörlerinde eşdeğerlik kanıtlanamıyorsa sonucu açıkça göster. Posta şifresiyle giriş ve yeni mesaj teslimi için mevcut doğrulama durumları ayrıca gösterilir.
- **Patterns to follow.** `mail_status`, `source_mail_quota_adjustments`, `verify_mail` ve mdbox doğrulama yolu.
- **Test scenarios.** Covers AE2–AE3. Kaynak erişimi ve kaynak değişimi sonucu etkilemeden güvenilir arşiv posta kanıtıyla doğrulama yapılır. Kaynak ölçümü tutarsız, hedef kota politikası farklı veya hedef posta sayısı uyumsuzsa ilgili kapı başarısız olur. Maildir ve mdbox senaryolarında yalnız doğrulanan deneme tarih alır.
- **Verification.** Dosyaların yerleşmesi, posta doğrulaması ve başarı tarihi farklı durumlarda doğru görünür.

### U5. Yedekler ekrani ve kullanim belgesi

- **Goal.** Operatörün yedek almasını, seçili yedeği aktarmasını ve geçmişi görmesini sağlamak.
- **Requirements.** R1, R3–R6. **Dependencies.** U1–U4.
- **Files.** `app/main.py`, `app/index.html`, `frontend/src/panel.tsx`, `frontend/src/transfers/page.tsx`, `frontend/src/transfers/history.tsx`, yeni `frontend/src/backups.tsx`, `tests/frontend.test.cjs`, `README.md`.
- **Approach.** `docs/ui-sdk.md` ve depo kapsamındaki shadcn/UI SDK becerilerini okuyup kurulu Nova belgelerini kullan. Mevcut panel kabuğu ve ortak Nova bileşenleriyle **Yedekler** rotasını ve kaynak, hedef ve onay diyaloglarını kur. Liste satırında tarih/saat dahil en son başarıyı, ayrıntıda her denemenin hedefini ve sonucunu göster. Zamanı tarayıcının yerel saat diliminde, Türkçe tarih ve saatle göster. Yeni deneme başlatma ve önceki denemeye dönme ayrı eylemlerdir. Yayınlama penceresini kapatan operatör, sayfayı yeniledikten sonra da bekleyen denemeyi açabilir veya durdurabilir. Durdurulan deneme geçmişte kalır ve hedef rezervasyonu güvenli temizlikten sonra bırakılır. Yayınlama onayında, arşivde posta kanıtı yoksa bunun doğrulanmış başarı tarihini engelleyeceğini belirt. Boş, yükleniyor, bağlantı kopuk ve yedek erişilemiyor durumlarını ayır. README'ye yedek alma, aktarım onayı, tarih anlamı ve birimlerin kurtarma koşullarını ekle.
- **Patterns to follow.** `frontend/src/components/ui`, `panel-fields.tsx`, `lib/api.ts` ve mevcut geçmiş yenileme ve odak iadesi.
- **Test scenarios.** Covers AE1–AE3. Tarayıcı kaynak formunda hedef alanı ve istek gövdesinde hedef bilgisi göstermez. Hazır olmayan yedek aktarımı başlatamaz. Hedef formu kaynak şifresi istemez. Klavye ve dar ekranda hazırlık/onay pencereleri çalışır. Başarısız son deneme önceki başarılı hedef ve tarihi gizlemez. Yenileme geçmişi ve mevcut aktarım girişini korur. Onay penceresini kapatıp sayfayı yeniden açan operatör bekleyen denemeyi durdurabilir ve aynı hedef yeni iş kabul eder. Eksik posta kanıtı nihai onaydan önce görünür.
- **Verification.** Playwright testi ve yerel panelde Nova arayüz kontrolü. Derlenmiş `app/static/sdk` çıktısı depoya eklenmez.

---

## Verification Contract

1. `README.md` içindeki ağsız Docker unittest komutuyla Python testlerini çalıştır. Özel olarak eski kayıt, iki hedef, kota/çakışma, arşiv kimliği veya anahtarı uyuşmazlığı ve yeniden bağlanma durumlarını kanıtla.
2. `npm --prefix frontend run check` ve `npm --prefix frontend test` ile TypeScript ve Playwright kapsamını doğrula.
3. `docker compose up -d --build --no-deps app` ile yerel paneli aç. Diğer Docker servislerine dokunma. Tarayıcıda yedek alma, liste, hedef onayı, ikinci deneme ve tarihlerin görünümünü doğrula.
4. Gerçek aktarım pilotunu operatör onayıyla yap. Kontrollü arşivi kaynak erişimi olmadan onaylı test hedefine aktar. Kaynak ve hedef iş kimliklerini, hedefte doğrulanan dosyaları ve varsa posta sonucunu kontrol et.

---

## Definition of Done

- Kaynak yedeği hedef bilgisi olmadan alınır, şifreli saklanır ve ayrı listede görünür.
- Hazır yedek, kaynak çevrimdışıyken de onaylanmış hedefe aktarılabilir. Dosya ve posta kontrolleri sonuca doğru yansır.
- Bir yedekten yapılan farklı denemeler izlenebilir. Başarı tarihi yalnız doğrulamadan sonra yazılır ve sonraki sorgularda sabit kalır.
- Yanlış Drive nesnesi, kayıp anahtar veya değişmiş hedef planı güvenli biçimde engellenir. Ortak yedek bir denemenin temizliğiyle silinmez.
- U1–U5 doğrulamaları ve mevcut aktarım regresyonları geçer. Deneme kodu, hassas kayıtlar ve üretilen frontend dosyaları değişiklik dışında kalır.
