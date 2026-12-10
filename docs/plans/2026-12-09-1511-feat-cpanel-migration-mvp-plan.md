---
title: cPanel Migration Tool MVP - Plan
type: feat
date: 2026-12-09
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---
# cPanel Migration Tool MVP - Plan

## Goal Capsule

- **Amaç:** Operatörün tek cPanel hesabının seçtiği web dosyalarını ve e-postalarını başka bir cPanel hesabına veri kaybı olmadan taşıması ve doğrulanamayan sonuçları açıkça görmesi.
- **Yöntem:** FastAPI tabanlı yerel panel ve yetenek kontrollü güvenli aktarım (KTD1–KTD4).
- **Yetki sırası:** Kullanıcının verdiği MVP gereksinimleri ve kapsamı genişletmeme talimatı; bu belgedeki R maddeleri; bunlara bağlı KTD kararları; uygulama birimleri.
- **Teslim şekli:** Kullanıcının bu oturumdaki talimatı geliştirme yetkisidir. Önce kullanılacak cihazda tek sayfalık panel bağımsız Docker Compose ile çalıştırılır; gerçek sunucularda kullanıcı düzeyinde SSH/Terminal, rsync ve dış bağlantı yetenekleri doğrulanır. Birincil yöntem doğrudan rsync + SSH aktarımıdır. Aşağıdaki birim sırası bu uygulama sırasını değiştirmez; yerel cihaz üzerinden aktarıma ancak ayrıca açık kullanıcı onayıyla geçilebilir.
- **Kullanıcının onayladığı güncel aktarım yolu:** Sunucular arası SSH ağı kapalı olduğundan kaynak → Google Drive → hedef yolu açıkça onaylandı. Yalnızca `public_html`, `etc`, `mail` kaynakta manifest ve SHA-256 özetleriyle arşivlenir, hedefte üretilen geçici anahtara şifrelenir ve onaylanan Drive klasörünün uygulamaya ait alt klasörüne gönderilir. Drive izni `drive.file` ile sınırlıdır. Uzak işler kontrol bağlantısından bağımsız çalışır; dosya içerikleri yerel cihazdan geçmez. Hedefte ayrı alana indirme, şifre çözme ve bütünlük kontrolünden sonra çakışmalar ve cPanel posta uyumu doğrulanır. Mevcut verilere kontrolsüz yazılmaz; ham kaynak UID/GID ve posta kimlik dosyaları körlemesine uygulanmaz. Bu oturumdaki güncel yol, aşağıdaki doğrudan rsync zorunluluğuna ilişkin ifadelerin yerine geçer; yeni bir alternatif motor çalışması değildir.
- **Durma koşulu:** Kritik ön kontrol başarısızsa hedefte yazma yapılmaz. Güvensiz işlem gerektiren bir protokol veya e-posta düzeltmesi zorlanmaz.
- **Tamamlama:** Kullanıcının daralttığı doğrulama kapsamı tamamlanır. Gerçek hesapla pilot, operatörün bilgileri ve açık onayıyla yapılır; pilot öncesinde üretime hazır iddiası kurulmaz.
- **Bu uygulamanın doğrulama kapsamı:** Yeni test altyapısı, iki protokol için sentetik sunucular ve ek dokümantasyon teslimleri zorunlu değildir; aşağıdaki test/dosya listeleri bu işleri başlatma gerekçesi olmaz. Yerel Compose çalışması, temel güvenlik, veri bütünlüğü, kesinti ve çakışma davranışları ile onaylı gerçek hesap pilotu doğrudan doğrulanır.
- **Yazma kapısı:** Disk kapasitesi, erişim yetkisi ve veri güvenliği doğrulanmadan hedefe yazılmaz. Gerekli olmayan API kontrolünün başarısızlığı bağımsız doğrulanmış dosya aktarımını engellemez; yalnızca o sonuca bağımlı işlem veya doğrulama engelli/doğrulanmamış olarak raporlanır. Hedef cPanel'in hesapları tanıması ve mesajların bütünlüğü doğrulanmadan e-posta başarısı ilan edilmez.

---

## Product Contract

### Summary

Tek hesap için `public_html/`, `etc/` ve `mail/` aktarımı hazırlanacak. Mevcut MVP kapsamı korunacak; bağlantı yetenekleri, çakışma güvenliği ve e-posta doğrulaması aktarımın çalışıp çalışamayacağını belirleyecek.

### Problem Frame

Root veya WHM yetkisi olmadan iki cPanel hesabı arasında dosya taşımak, hedefte kullanılabilir bir site ve e-posta hesabı bulunduğunu tek başına göstermez. Operatörün aktarım durumuyla kullanım doğrulamasını ayrı görebilmesi gerekir.

### Requirements

**Arayüz ve kurulum — kaynak plan §1–4, §11**

- R1. Aynı anda yalnızca bir hesap aktarımı çalışır; kaynak ve hedef için sunucu adresi, cPanel kullanıcı adı ve şifre alınır.
- R2. Python/FastAPI, HTML/Bootstrap, SSE ve bağımsız Docker Compose kullanılır; ARM64/AMD64 üzerinde macOS veya DGX Spark kurulumu desteklenir.
- R3. Tek sayfalık Türkçe responsive panelde üç klasör varsayılan seçilidir; bağımsız olarak kapatılabilir.
- R4. Panel bağlantı testi, başlat, durdur, devam et, hatalı dosyaları yeniden aktar ve sonuç raporunu indir işlemlerini sunar.
- R5. Kaynak ve hedef adresleri bağımsız kaydedilir, güncellenir, temizlenir ve açılışta doldurulur; bağlantı sonucu kaydı etkilemez.
- R6. `settings.json` yalnızca hassas olmayan ayarlar içerir ve Docker volume içinde güncelleme, yeniden başlatma ve container yeniden oluşturma boyunca korunur.

**Ön kontrol — kaynak plan §5**

- R7. İki hesabın kullanıcı düzeyinde SSH/Terminal ve rsync erişimi, sunucular arası dış SSH bağlantısı, gerçek home eşlemesi, seçili klasör izinleri, dosya sayısı ve boyutu kontrol edilir. Gerekli cPanel kontrolleri kullanıcı düzeyindeki UAPI üzerinden yapılabilir.
- R8. Hedef disk ve inode kotası, domain uyumluluğu, mevcut dosyalar, çakışmalar ve e-posta yapılandırmaları karşılaştırılır; kritik kontrol geçmeden aktarım başlamaz.
- R9. Gerçek ortamın desteklemediği veya yetki nedeniyle doğrulanamayan kritik işlemler BLOCKED olur; kullanılmayan alternatif protokolün erişilememesi tek başına engel değildir.

**Dosya motoru — kaynak plan §6**

- R10. Birincil yöntem kullanıcı düzeyinde rsync + SSH ile doğrudan sunucudan sunucuya aktarımdır. Desteklenmiyorsa operatöre bildirilir; açık onayı olmadan uygulamanın cihazından veri akıtılmaz. Güvensiz FTP kullanılmaz.
- R11. Klasör yapısı, gizli dosyalar ve mtime korunur; izinler mümkün olduğu ölçüde korunur ve kaynak UID/GID hedefe uygulanmaz.
- R12. İşlemler ilgili hesabın home sınırında kalır; sembolik bağlantılar denetlenir ve kaynak public_html, etc ve mail verilerinde hiçbir yazma veya silme işlemi yapılmaz. Doğrudan iş için gereken özel kontrol alanı ve süreli erişim kayıtları bu verilerden ayrı tutulur; yalnızca ilgili işe ait kayıtlar güvenle temizlenir.
- R13. Büyük dosyalar sınırlı bellekle parça parça aktarılır; en fazla üç paralel dosya çalışır ve başarısız dosya ilk denemeden sonra en fazla üç kez yeniden denenir.
- R14. Yarım dosyalar tamamlandı sayılmaz; protokol destekliyorsa güvenli devam edilir ve tekrar aktarım gereksiz kopya oluşturmaz.
- R15. Hedefteki farklı dosya, doğrulanmış yedeği alınmadan ve operatörün o çakışma için onayı olmadan değiştirilmez.
- R16. Doğrudan yöntemde dosya içeriği yerel cihazdan geçmez; geçici alan hosting sunucusunda sınırlı, erişimi kısıtlı ve `public_html` dışında tutulur, işlem sonunda hassas geçici içerik temizlenir.

**E-posta ve doğrulama — kaynak plan §7, §9**

- R17. Kaynak/hedef e-posta hesapları, `etc` yapılandırması, şifre hash uyumluluğu, sahiplik, izinler, eski mutlak yollar ve sembolik bağlantılar denetlenir.
- R18. Mevcut hash'ler ancak uyumluluk doğrulanırsa değiştirilmeden aktarılır; şifre sıfırlanmaz ve hash içeriği loglanmaz.
- R19. Hedef cPanel'in hesapları tanıması, gelen/giden/taslak/diğer klasörler, mesaj sayıları ve bütünlük doğrulanır; yalnızca klasör kopyalanması e-posta başarısı sayılmaz.
- R20. Kaynakta aktarım sırasında değişen dosyalar tespit edilir; yeni e-postalar için yeniden tarama/senkronizasyon yapılabilir ve hedefteki mevcut e-postalar silinmez veya farklı içerikle değiştirilmez.
- R21. Yapı, dosya sayısı, boyut, SHA-256, gizli dosyalar, izinler ve hedef cPanel erişimi karşılaştırılır; her kontrol PASS, FAIL, BLOCKED veya NOT VERIFIED raporlanır.
- R22. Yetkiyle çözülemeyen sahiplik/izin/önbellek sorunu BLOCKED olur; posta kutusu şifresi sağlanamadığı için yapılamayan gerçek oturum açma testi NOT VERIFIED olur.

**Güvenlik ve ilerleme — kaynak plan §4, §8, §10–12**

- R23. Kullanıcı adı, şifre ve token kalıcı uygulama ayarlarına yazılmaz; şifreler kalıcı iş kaydında, URL'de, logda, hatada veya Git'te bulunmaz.
- R24. TLS sertifika ve SSH sunucu kimliği doğrulaması zorunludur; panel varsayılan olarak yalnızca `http://localhost:8090` üzerinden erişilir.
- R25. Toplam/klasör yüzdesi, dosya ve byte sayıları, hız, kalan süre, başarılı/başarısız sayılar ve canlı kayıtlar gerçek ölçümlere dayanır.
- R26. Otomatik testler, kurulum/kullanım README'si, Dockerfile, `docker-compose.yml`, `requirements.txt`, ayar mekanizması ve pilot raporu teslim edilir.

### Scope Boundaries

MySQL, WHM/Transfer Tool, root erişimi, DNS/nameserver değişikliği, hosting hesabı oluşturma, üyelik ve kullanıcı yönetimi, toplu aktarım arayüzü kapsam dışıdır.
Mevcut Docker servislerine, ağlarına veya volume'lerine müdahale edilmez.
Toplu aktarım için kuyruk sistemi, çok kiracılı mimari veya eklenti altyapısı kurulmaz; tek hesabın aktarım mantığı arayüzden ayrılmasıyla yetinilir.

### Acceptance Examples

- AE1. Covers R5–R6. Kaynak adresi değiştirilip bağlantı testi başarısız olduğunda son geçerli adres korunur; hedef adresi değişmez ve container yeniden oluşturulunca ikisi geri gelir.
- AE2. Covers R14–R15. Büyük dosya yarıda kesildiğinde nihai dosya başarılı görünmez; devam sırasında aynı kaynak ve doğrulanmış kısmi veri kullanılır.
- AE3. Covers R19–R22. Dosyalar eşleşse bile hedef cPanel hesabı tanımıyorsa sonuç e-posta başarısı değildir; yetki engeli BLOCKED olarak görünür.
- AE4. Covers R20. İkinci taramada yeni Maildir mesajı eklenir; hedefteki mevcut farklı mesaj korunur ve silme işlemi yapılmaz.

---

## Planning Contract

### Key Technical Decisions

- KTD1. **Tek FastAPI süreci ve tek aktif iş.** Aktarım işçisi istek/SSE bağlantısından bağımsız yürür; Redis, Celery veya ayrı servis eklenmez. SSE kopması işi durdurmaz. R1–R4, R25.
- KTD2. **Birincil yöntem doğrudan rsync + SSH.** Önce iki hesabın kullanıcı düzeyinde SSH/Terminal, rsync ve dış bağlantı yetenekleri gerçek sunucularda doğrulanır. Aktarım hosting sunucusunda kontrol bağlantısından bağımsız bir süreçte çalışır; uygulama yalnızca bağlantı, başlatma, durdurma, gerçek ilerleme ve sonuç doğrulamasını yönetir. Dosya içerikleri ve mesaj gövdeleri yerel cihazdan geçmez; hash ve envanter sunucuda hesaplanır, yalnızca metadata/sonuçlar alınır. Yerel internet veya panel bağlantısı kesilse de iş sürer; yeniden bağlanınca aynı uzak işin kimliği ve durumu alınır, ikinci iş başlatılmaz. Sunucu kimliği doğrulanmış SSH, yalnızca iş için kısıtlanmış ve süreli geçici erişim, izinleri kısıtlı uzak çalışma alanı ve erişimin iptali korunur; hesap şifreleri veya özel anahtarlar kalıcı yerel iş kayıtlarına yazılmaz. Rsync hedefte özel staging alanına yazar; silme ve kontrolsüz üzerine yazma yoktur, yalnızca public_html, etc ve mail kapsanır ve mevcut çakışma/yedek/izin/e-posta kapıları korunur. Doğrudan aktarım desteklenmiyorsa neden bildirilir; kullanıcı ayrıca açıkça onaylamadıkça yerel cihaz üzerinden aktarıma geçilmez. Root, WHM, MySQL ve DNS kullanılmaz. R10, R13–R16, R21, R23–R25.
- KTD3. **Yetenek kontrolü, sessiz yöntem değişikliği değil.** Her uç için kullanıcı düzeyinde SSH/Terminal, rsync, dış SSH bağlantısı, gerçek home, listeleme, okuma/yazma, güvenli staging/rename, izin ve doğrulama imkânları kaydedilir. Eksik yetenek doğrudan aktarımı BLOCKED yapar; otomatik SFTP/FTPS veya dosya API'si motoruna geçilmez. R7–R14.
- KTD4. **Belgeli UAPI işlevleri kullanılır.** Doğrulanmış kullanıcı SSH oturumunda mevcut UAPI CLI kullanılabilir; web API'sinin erişilememesi tek başına bu yolu engellemez. Gereken home/domain/kota/e-posta kontrolleri `Variables/get_user_information`, `DomainInfo/list_domains`, `DomainInfo/single_domain_data`, `Quota/get_quota_info`, `Quota/get_local_quota_info` ve `Email/list_pops` işlevlerinden seçilir; gereksiz çağrılar zorunlu kapı yapılmaz. Kesin alanlar ve hata anlamları `docs/cpanel-capabilities.md` içindedir. Hesap değişkenleri açıkça seçilir; gereksiz token/kişisel alanlar istenmez, kaynak e-posta listesinde `no_validate=1` kullanılır. Belgenin varlığı sunucunun erişim izni verdiğini kanıtlamaz. R7–R9, R17, R23.
- KTD5. **Ayarlar ve iş günlüğü ayrıdır.** `/data/settings.json` atomik yazılır; adresin geçerli sayılması sözdizimsel host doğrulamasıdır, bağlantı başarısı değildir. Şema sadece kaynak/hedef adresini kabul eder, kullanıcı bilgisi içeren URL'yi reddeder. SSH standart portu bağlantı katmanında varsayılandır; standart dışı port gerekiyorsa aynı formda küçük bir bağlantı alanı kullanılır, ayrı ayarlar sayfası açılmaz. Mevcut güvenilmiş known_hosts kaydı otomatik kullanılır; eşleşen kayıt varken elle parmak izi girişi istenmez. Bilinmeyen veya değişmiş anahtar otomatik kabul edilmez. R5–R7, R23.
- KTD6. **Şifreler bellekte; uzak iş bağlantıdan bağımsızdır.** Hosting sunucusundaki özel iş alanı iş kimliği, PID/süreç kimliği, ilerleme, çıkış kodu ve doğrulama durumunu tutar. Yerelde yeniden bağlanmak için gerekli, sır içermeyen uzak iş kimliği/adres eşlemesi tutulabilir; kullanıcı adı, şifre, özel anahtar ve API oturumları kalıcı yerel kayda yazılmaz. Yerel uygulama veya internet kesintisi uzak işi durdurmaz. Bilgiler tekrar girildiğinde hesap, iş kimliği ve süreç doğrulanarak mevcut durum alınır; ikinci aktarım başlatılmaz. Durdurma yalnızca doğrulanmış ilgili uzak işi etkiler. İşe özel geçici erişim süre sonunda veya tamamlanma/durdurma sırasında iptal edilir. R14, R23.
- KTD7. **Geçici hedefe yaz, sunucuda doğrula, yayımla.** Her dosya önce hedef home içinde, `public_html` dışında ve nihai hedefle aynı dosya sistemindeki erişimi kısıtlı geçici alana gider. Bu yerleşim ve güvenli rename sağlanamıyorsa ilgili aktarım BLOCKED olur. SHA-256 her uçta kullanıcı düzeyinde hesaplanır; dosya içeriği kontrol cihazından geçirilmez. Devamda kaynağın değişmediği ve kısmi içeriğin eşleştiği doğrulanır; destek yoksa yalnızca ilgili dosya sıfırdan aktarılır. Çakışma onayı envantere bağlıdır ve hedef değişirse yenilenir. R14–R16, R21.
- KTD8. **Kota ve yedekler aynı bütçede.** Hesaplama yeni veri, kısmi dosya ve korunacak çakışma yedeklerini kapsar. Sadece mevcut dosya boyutlarını çıkarmak yeterli kabul edilmez; kota/inode bilgisi bilinmiyorsa kritik ön kontrol geçmez. Kota API'sindeki sıfırlar sınırsız veya kapalı kota anlamına gelebilir; yeterli fiziksel kapasite kanıtı sayılmaz. Yerel kota byte cinsinden, toplam kota MB alanlarıyla ayrı değerlendirilir. Yedekler kısıtlı hedef home alanında tutulur, hassas geçici dosya gibi otomatik silinmez ve konumları raporlanır. R8, R15–R16.
- KTD9. **E-posta bütünlüğü ayrı kapıdır.** Domain eşlemesi otomatik yeniden adlandırılmaz. `etc` seçiliyse eksik hedef posta kutusunu mevcut hash'le tanıtmak için belgeli `Email/add_pop(password_hash)` yolu kullanılır; düz `password` aynı çağrıya eklenmez. Hedefe özgü oluşturulan UID/GID, home ve önbellek kayıtları kaynak dosyalarla körlemesine ezilmez. Yedek/onay, hash uyumluluğu ve sırları URL'ye taşımayan çağrı koşulları `docs/cpanel-capabilities.md` içinde tanımlıdır; karşılanamazsa ilgili işlem BLOCKED olur. `etc` seçili değilse hesap/hash yazılmaz. `mail` tek başına seçilebilir ancak hesap tanınması ayrıca doğrulanır. Mevcut Maildir dosya adı farklı içerikle çakışırsa üzerine yazılmaz. R15, R17–R24.
- KTD10. **Home ve tarayıcı sınırları korunur.** Kaynak/hedef aynı hesap veya örtüşen home ise aktarım engellenir. Dizin geçişi ve hedefte symlink üzerinden kaçış engellenir; güvenli göreli symlink ancak home içindeki karşılığı ve protokol desteği doğrulanırsa yeniden kurulur, takip edilmez. İlk SSH anahtarı doğrulanmış parmak iziyle kabul edilir; otomatik güvenme ve kimlik kontrolünü kapatma yoktur. Yerel panelde Host/Origin kontrolü ve bellekteki oturuma bağlı işlem koruması kullanılır; üyelik eklenmez. R12, R23–R24.
- KTD11. **Gerçek payda ve ayrı doğrulama.** Tarama bitmeden yüzde/ETA bilinmiyor gösterilir. Byte yüzdesi geçerli manifestte yazılmış benzersiz byte'lardan hesaplanır; yeniden denemeler iki kez sayılmaz. Yüzde 100 byte taşınması işin doğrulandığı anlamına gelmez. Boş klasör ve sıfır-byte dosyalar dosya/dizin sayısıyla tamamlanır. R21, R25.

Doğrudan rsync + SSH bu oturumda kullanıcı tarafından seçilmiştir; alternatif mimari çalışması yapılmaz. SFTP/FTPS üzerinden yerel veri akışı ancak doğrudan yolun desteklenmediği bildirildikten ve ayrıca açık kullanıcı onayı alındıktan sonra değerlendirilebilir.

### High-Level Technical Design

```mermaid
flowchart TB
  UI[Tek sayfa panel] --> API[FastAPI ve bellek oturumu]
  API --> JOB[Tek is motoru]
  JOB --> CP[UAPI on kontrol ve e-posta kontrolu]
  JOB --> IO[Hosting sunucusunda bagimsiz rsync + SSH isi]
  CP --> SRC[Kaynak cPanel]
  CP --> DST[Hedef cPanel]
  SRC -->|Dogrudan dosya verisi| DST
  IO -->|Baslatma ve durum| SRC
  IO -->|Dogrulama| DST
  JOB --> DATA[Settings ve sir icermeyen is gunlugu]
  JOB --> SSE[SSE durum ve temizlenmis log]
  SSE --> UI
```

```mermaid
stateDiagram-v2
  [*] --> Preflight
  Preflight --> Blocked: kritik kontrol gecmez
  Preflight --> Ready: kontroller gecer ve gereken onay alinir
  Ready --> Running: baslat
  Running --> Paused: operatorun dogrulanmis durdurma istegi
  Paused --> Preflight: bilgiler ve devam denetimi
  Running --> Verifying: aktarim denemeleri biter
  Verifying --> Reported: kontrol sonuclari hazir
  Reported --> Preflight: hatali dosya veya yeni posta icin tekrar
```

İş durumlarıyla kontrol sonuçları farklıdır: `Reported` içindeki her denetim R21'deki dört sonuçtan birini taşır.
Ağ/yazma hataları dosya bazında raporlanır; oturum güvenliği veya kritik ön koşul kaybı bütün işi duraklatır.

```mermaid
sequenceDiagram
  participant W as Hosting sunucusundaki is motoru
  participant S as Kaynak
  participant T as Hedef
  W->>S: Listele ve metadata kaydet
  W->>T: Kota ve cakisma kontrolu
  W->>S: Parcali salt okunur akis
  W->>T: Ayrilmis gecici dosyaya yaz
  W->>S: Kaynak degisimi ve SHA-256 kontrolu
  W->>T: Gecici dosya SHA-256 kontrolu
  W->>T: Gerekiyorsa onayli yedek ve guvenli rename
  W->>T: Nihai dosya ve metadata kontrolu
```

Kaynakta değişiklik saptanan dosya tamamlandı sayılmaz; yeniden taramada tekrar ele alınır.
Canlı e-posta trafiği durdurulmadığından tüm hesabın tek anlık görüntüsü garanti edilmez; son tarama zamanı ve kalan değişiklikler raporlanır.

### Environment Verification Gates

Belge düzeyindeki iki soru kapandı: gereken UAPI işlevleri ve `Email/add_pop` üzerindeki `password_hash` alternatifi resmî şemada mevcut. Ayrıntılar `docs/cpanel-capabilities.md` içindedir.

U1/U4'ün gerçek sunucudaki izin, kota bilgisi ve hash kabulü testleri hâlâ gereklidir. Hash içeriği doğrudan aktarılan etc verisinden hosting sunucusunda işlenir; kontrol cihazına alınmaz, URL'ye veya loga yazılmaz. Kullanılan UAPI erişim yönteminde güvenli sır girdisi gerçek ortamda doğrulanmalıdır. HTTPS kullanılırsa sırlar yalnızca doğrulanmış gövdede taşınır; belgelerden POST kabulü varsayılmaz. Kullanıcı düzeyindeki CLI kullanılabiliyorsa HTTPS POST'un erişilememesi ayrıca engel değildir. Başarısız gerekli koşul R9 uyarınca BLOCKED kalır; root/WHM veya şifre sıfırlamasıyla aşılmaz. Bu kapılar mevcut preflight ve pilot kapsamındadır, yeni özellik değildir.

### Risks and Dependencies

- Kullanıcı SSH/Terminal, rsync, dış bağlantı ve UAPI izinleri sağlayıcıya bağlıdır; yalnızca cPanel kullanıcı adı/şifreyle her sunucu çiftinin destekleneceği vaat edilmez.
- Yerel cihazın iki sunucuya SSH ile erişebilmesi, sunucuların birbirine erişebildiğini kanıtlamaz. Doğrudan yol iki yönde ayrı kontrol edilir; en az bir güvenli yön çalışmalıdır. U1 yetenek kanıtı U3'te transfer iznini belirler.
- Mevcut hash'le yeni posta kutusu tanıtma API'si belgelenmiştir; her sunucu çiftinin aynı hash biçimini kabul ettiği henüz kanıtlanmamıştır. U4'te hedefin hesabı tanıması ve uygun pilot doğrulaması gerekir. Root gerektiren izin onarımı resmî destek makalesine göre kapsam dışıdır; uygulama bu durumda BLOCKED raporlar.
- Standart dışı portlar ve doğrulanmış SSH parmak izi operatör/sağlayıcı girdisidir; bilinmiyorsa ilgili uç BLOCKED kalır.
- Canlı hedefte eşzamanlı değişiklik, protokollerin atomik karşılaştırmalı yazma garantisi olmaması nedeniyle risklidir. Çakışan dosya yayımlanırken hedef yeniden denetlenir; aktif posta dosyaları R20 uyarınca değiştirilmez. Çözülemeyen yarışta yazma yapılmaz.
- Tam SHA-256 karşılaştırması iki uçtan ek okuma ve ağ trafiği gerektirir; doğrulama aşaması ilerlemeden ayrı gösterilir.

---

## Implementation Units

### U1. Baglanti ve yetenek sozlesmesi

**Goal:** Desteklenen sunucu çiftini veri değiştirmeden belirlemek.
**Requirements:** R7–R10, R17, R23–R24.
**Dependencies:** Yok.
**Files:** `app/cpanel.py`, `app/transports.py`, `app/security.py`, `docs/cpanel-capabilities.md`, `tests/test_connections.py`, `tests/test_paths.py`.
**Approach:** KTD2–KTD4 ve KTD10 doğrultusunda iki gerçek hesapta kullanıcı SSH/Terminal, rsync, dış bağlantı ve home/izin/kapasite kontrolleri salt okunur yapılır. Uygunsa tek doğrudan aktarım yolu uygulanır. İşlev/alan seçimi için hazır `docs/cpanel-capabilities.md` esas alınır; mümkünse kullanıcı düzeyindeki UAPI CLI ile erişilir. Doğrudan yolun yokluğu veya gerekli güvenli yazma koşulunun sağlanamaması açıkça bildirilir; ayrı onay olmadan yerel veri akışına dönülmez.
**Patterns:** Mevcut kod yoktur; belgeli UAPI JSON cevapları ve protokol kütüphanelerinin doğrulanmış bağlantı davranışı esas alınır.
**Test scenarios:**
1. Doğru/yanlış giriş, zaman aşımı ve API hatası temizlenmiş Türkçe sonuç üretir; sırlar dışarı çıkmaz.
2. Bilinmeyen/değişen SSH sunucu anahtarı bağlantıyı engeller; mevcut güvenilmiş kayıt eşleşiyorsa elle parmak izi istenmez. Hesap giriş anahtarı sunucu kimlik anahtarıyla karıştırılmaz.
3. İki hesapta SSH/Terminal ve rsync bulunsa bile iki yönde dış SSH bağlantısı yoksa doğrudan aktarım BLOCKED olur; açık onay olmadan yerel cihazdan aktarıma geçilmez.
4. Gerçek hesap home sınırı doğrulanır; `..`, mutlak kaçış ve dışarı giden symlink reddedilir.
5. Eksik kota/inode alanı ve belirsiz sıfırlar yeterli kapasite sayılmaz; fiziksel kapasite ve hesap kotası ayrılır, MB/byte alanları karıştırılmaz.
6. Domain API'si `status=1` ile boş alanlar döndürürse uyumluluk PASS olmaz; hesap değişkenleri seçilerek istenir ve kaynak e-posta listeleme çağrısı doğrulama/onarım istemez.
**Verification:** Her kullanılacak API işlevinin belge bağlantısı ve örnek yanıt alanları kaydedilir; desteklenmeyen sunucu için uydurma başarı yoktur. Birim testleri hata sınıflandırmasını kanıtlar, sağlayıcı uyumluluğunu tek başına kanıtlamaz.

### U2. Yerel panel ve kalici adresler

**Goal:** Operatörün bağlantıları tek formdan yönetmesi ve adreslerini kaybetmemesi.
**Requirements:** R1–R6, R23–R24.
**Dependencies:** U1.
**Files:** `app/main.py`, `app/settings.py`, `app/templates/index.html`, `app/static/app.js`, `app/static/bootstrap.min.css`, `tests/test_settings.py`, `tests/test_panel.py`.
**Approach:** KTD1, KTD5 ve KTD10 uygulanır. Bootstrap yerel statik dosyadır; form kaydı geciktirilerek yapılır ve eski yanıtın yeni adresi geri alması engellenir. Adres temizlemek açık silme işlemidir; geçersiz ara yazım önceki geçerli kaydı bozmaz.
**Patterns:** FastAPI route/template ayrımı ve atomik JSON dosyası; plan hazırlandığında ayrı bir ön yüz derlemesi yoktu. Güncel yapı için [UI SDK geliştirme kılavuzuna](../ui-sdk.md) bakın.
**Test scenarios:**
1. Covers AE1. Kaynak/hedef kayıt, güncelleme ve silme birbirinden bağımsızdır; yenileme ve yeni tarayıcı oturumunda değerler gelir.
2. Geçersiz adres veya kullanıcı bilgisi içeren URL kayıt edilmez; şifre/kullanıcı adı/token alanı JSON'a sızmaz.
3. Hızlı adres değişikliklerinde eski istek son değeri ezmez; bağlantı hatası ayarları geri almaz.
4. Haricî Origin/Host üzerinden başlatma veya ayar değiştirme reddedilir; localhost formu çalışır.
5. Üç klasör varsayılan seçilir; hiçbir klasör seçilmemesi başlatmayı engeller ve küçük ekranda butonlara erişilir.
**Verification:** API/template testleri kalıcılık ve güvenlik sözleşmesini gösterir; gerçek responsive kullanım ayrıca tarayıcıda kontrol edilir.

### U3. Preflight ve guvenli dosya aktarimi

**Goal:** Seçili klasörleri geri alınabilir, devam edilebilir biçimde taşımak.
**Requirements:** R7–R16, R20–R21, R23.
**Dependencies:** U1, U2; `etc` yazma kapısı U4 tamamlanana kadar kapalıdır.
**Files:** `app/preflight.py`, `app/transfer.py`, `app/jobs.py`, `tests/test_preflight.py`, `tests/test_transfer.py`, `tests/test_resume.py`.
**Approach:** KTD6–KTD8, KTD10–KTD11 uygulanır. Önce manifest çıkarılır; çakışmalar dosya bazlı gösterilir. Kullanıcının durdurması yeni görevleri keser, açık akışları güvenli kapatır ve devam noktasını kaydeder.
**Patterns:** U1 adaptörleri ve U2'nin atomik dosya yazımı; haricî görev kuyruğu yoktur.
**Test scenarios:**
1. Yetersiz disk veya inode, aynı hesap, eksik seçili klasör ve kritik erişim hatası hedef yazımını engeller.
2. Gizli, büyük, sıfır-byte dosya ve boş dizin aktarılır; izin ve mtime sonuçları ayrı doğrulanır.
3. Covers AE2. Akış/uygulama kesintisinden sonra şifreler tekrar girilerek devam edilir; değişmiş kaynak veya yanlış kısmi içerik tamamlandı sayılmaz.
4. En fazla üç dosya eşzamanlı çalışır; ilk deneme sonrası üç retry sınırı aşılmaz ve yeniden deneme sayaçları şişirmez.
5. Çakışma onayı yoksa hedef korunur; yedek başarısızsa değiştirme yapılmaz, rename başarısızsa yedek ve kısmi durum raporlanır.
6. Aynı dosyalar ikinci aktarımda atlanır; hash'i farklı aynı-boyut dosya yanlışlıkla eşit sayılmaz.
7. Hedef symlink değişimi veya kaynak dosyanın tarama sonrası değişmesi nihai başarıyı engeller.
8. Web dosyası aktarılırken kısmi içerik `public_html` altında bulunmaz; korumalı alan veya güvenli rename sağlanamıyorsa yazma engellenir.
**Verification:** Sentetik hedeflerde yedek, durdurma ve devam davranışı ispatlanır; kaynak adaptöründe hiçbir yazma/silme çağrısı gerçekleşmez. Sahte adaptör testleri gerçek protokol semantiği yerine geçmez.

### U4. E-posta uyumlulugu ve sonuc dogrulamasi

**Goal:** Dosya aktarımından ayrı, dürüst bir e-posta kullanım sonucu üretmek.
**Requirements:** R17–R22.
**Dependencies:** U1, U3.
**Files:** `app/email_checks.py`, `app/verification.py`, `tests/test_email_checks.py`, `tests/test_verification.py`, `tests/fixtures/maildir/`, `docs/cpanel-capabilities.md`.
**Approach:** KTD9 ve KTD7 üzerinden domain/hesap karşılaştırması ve `etc` izin kapısı bağlanır. Yalnızca eksik posta kutuları resmî hash girdisiyle tanıtılır; mevcut hedef hesapları yeniden oluşturulmaz. Hash dosyaları işlenirken içerik hata/log nesnelerine konmaz. Başlangıç/son envanter karşılaştırması yeni mesajlar için tekrar taramayı besler; silme eşitlemesi yapılmaz.
**Patterns:** U1 salt-okunur API kontrolleri ve U3 manifest/hash doğrulaması.
**Test scenarios:**
1. Covers AE3. Kopya dosyalar eşleşse de hedef hesap listesinde eksiklik varsa e-posta başarı sayılmaz.
2. Uyumsuz domain, hash biçimi veya sahiplik yetkisi `etc` yazımını bloke eder; hash loglarda görünmez.
3. Covers AE4. Yeni mesaj ikinci taramada eklenir; mevcut farklı içerikli hedef mesaj korunur.
4. Gelen/giden/taslak/diğer klasörlerin mesaj sayısı ve SHA-256 farkı raporlanır; posta kutusu şifresi yoksa giriş testi NOT VERIFIED olur.
5. `public_html`, `etc`, `mail` ayrı seçimleri doğru kontrolleri çalıştırır; `etc` kapalıyken hesap/hash yazılmaz ve dosya kopyası e-posta kullanımını otomatik başarılı yapmaz.
6. Eksik hedef posta kutusunda yalnızca `password_hash` gönderilir; düz şifre üretilmez. Tekrar çalıştırmada mevcut hesap oluşturulmaz, farklı mevcut hash otomatik değiştirilmez.
7. Kaynak metadatası hedef UID/GID/home değerlerini ezmez; kök yetkisi gerektiren onarım BLOCKED olur. Hash'in URL'ye veya loga gittiği çağrı engellenir; API cevabı tek başına gerçek oturum açma PASS sayılmaz.
**Verification:** Sentetik testler sınıflandırmayı kanıtlar; gerçek cPanel'in hash'i kabul etmesi ve hesapları tanıması yalnızca uygun gerçek ortam testiyle doğrulanır.

### U5. SSE ilerleme, tekrar deneme ve rapor

**Goal:** Operatörün gerçek durumu görmesi ve sonucu indirebilmesi.
**Requirements:** R4, R20–R25.
**Dependencies:** U2–U4.
**Files:** `app/events.py`, `app/report.py`, `app/main.py`, `app/static/app.js`, `app/templates/index.html`, `tests/test_events.py`, `tests/test_report.py`.
**Approach:** KTD1 ve KTD11 uygulanır. SSE yeniden bağlanınca güncel snapshot alınır; sınırsız log biriktirilmez. Tekrar deneme yalnızca başarısız dosyaları, yeniden senkronizasyon ise değişmiş/yeni dosyaları tarar. Rapor indirilebilir JSON olur; ayrı rapor ekranı eklenmez.
**Patterns:** U3 iş durumu ve U4 kontrol sonuçları tek veri kaynağıdır.
**Test scenarios:**
1. Tarama sırasında bilinmeyen toplam/ETA uydurulmaz; ölçülü byte artışı klasör/toplam yüzdelerini besler.
2. SSE bağlantısı kesilince iş sürer; yeniden bağlantıda aynı dosyalar çift sayılmaz.
3. Durdur/devam/yeniden dene yanlış durumda iş başlatmaz; ikinci eşzamanlı aktarım reddedilir.
4. Rapor PASS/FAIL/BLOCKED/NOT VERIFIED nedenlerini ve yedek konumlarını içerir; şifre, token ve hash içeriği içermez.
5. Aktarım yüzdesi 100 iken doğrulama bitmemişse arayüz tamamlandı göstermez; yavaş veya durmuş aktarımda ETA güvenilir değilse bilinmiyor gösterir.
**Verification:** Gerçek iş olaylarıyla panel sayıları karşılaştırılır; SSE/rapor testleri tarayıcı görünümünün yerini tutmaz.

### U6. Docker, uc uca dogrulama ve pilot

**Goal:** İzole kurulumu ve MVP'nin kabul kanıtını teslim etmek.
**Requirements:** R2, R6, R23–R26; kaynak plan §10–12'nin tamamı.
**Dependencies:** U1–U5.
**Files:** `Dockerfile`, `docker-compose.yml`, `requirements.txt`, `requirements-dev.txt`, `.dockerignore`, `.gitignore`, `README.md`, `tests/integration/test_transfer_protocols.py`, `tests/integration/test_compose_persistence.py`, `docs/pilot-report.md`.
**Approach:** Non-root tek uygulama container'ı, kendi Compose proje adı ve named volume kullanılır. Host portu `127.0.0.1:8090` olarak bağlanır. Kütüphanelerin ARM64/AMD64 uyumlu sürümleri uygulama sırasında sabitlenir; geliştirme test servisleri yalnızca izole sentetik ortamda çalışır.
**Patterns:** U2 ayar dosyası ve U3 günlük dizinleri aynı volume altında, ayrı dosyalardır.
**Execution note:** Paketleme için önce kurulum/başlatma smoke kanıtı, ardından gerçek protokol entegrasyonu aranır.
**Test scenarios:**
1. Her iki mimaride image oluşturulur ve panel açılır; mevcut Docker servislerine/ağlarına dokunulmaz.
2. Covers AE1. Restart, recreate ve image güncellemesinde adresler korunur; temizlenen adres geri gelmez.
3. Doğrudan rsync + SSH yolunda büyük/gizli dosya, bağlantı kesilse de hosting sunucusunda devam, yeniden bağlanınca aynı işin durumunu alma, kontrollü durdurma, yedekleme ve sunucuda SHA-256 doğrulaması kanıtlanır; dosya içeriği yerel cihazdan geçirilmez.
4. Container/geçici alan/ayarlar/rapor taramasında test şifreleri bulunmaz; hedefte hassas kısmi dosya temizliği doğrulanır.
5. Gerçek tek hesap pilotunda hedef e-posta tanıma ve mesaj bütünlüğü raporlanır; kaynak öncesi/sonrası envanteri karşılaştırılır.
**Verification:** README kurulum, standart dışı port/anahtar doğrulaması, volume silme uyarısı, desteklenmeyen ortamlar ve devam kullanımını kapsar. Pilot yapılmadıysa rapor bunu açıkça söyler; sentetik test gerçek cPanel kanıtı yerine geçirilmez.

---

## Verification Contract

Mevcut kod veya test çalıştırıcısı yoktur; planlama sırasında test çalıştırılmadı.
Uygulama aşamasında `pytest` tabanlı birim ve ayrı protokol/Compose entegrasyon testleri kurulacaktır.

- U1–U5 birim testleri ve U6 gerçek protokol testleri ayrı sonuçlarla kaydedilir.
- Kaynak plan §10'daki her kabul maddesi ilgili R/U ve test sonucuna bağlanır; kapsanmayan madde PASS sayılmaz.
- Gerçek tarayıcıda responsive panel, bağlantı, adres kalıcılığı, tüm butonlar ve SSE yeniden bağlanması kontrol edilir.
- İki mimari ve Compose kalıcılığı gerçek çalıştırma kanıtı gerektirir; yapılmayan ortam NOT VERIFIED kalır.
- `etc`/`mail` başarı iddiası için gerçek cPanel doğrulaması gerekir; sağlayıcı yetkisi eksikse BLOCKED, çalıştırılmamış kontrol NOT VERIFIED olur.
- Kaynak öncesi/sonrası karşılaştırmada canlı sunucunun kendi değişiklikleri uygulamanın yazmasıyla karıştırılmaz; kaynak istemcinin salt-okunur olduğu ayrıca kanıtlanır.
- Kaynak/hedef sentetik parolalarıyla URL/log/hata/ayar/rapor sızıntı denetimi yapılır; SQL/MySQL işlemi veya bağlantısı bulunmaz.

---

## Definition of Done

- Altı birimin doğrulama çıktıları ve kaynak kabul kriterlerinin izlenebilir sonuçları vardır.
- Başarısız, engelli ve yapılmamış kontroller başarılı aktarım altında gizlenmez.
- Kalıcı ayarlar ve devam günlüğü sır içermez; hassas geçici içerik temizlenmiştir, hedef yedekleri raporlanmıştır.
- Dockerfile, Compose, requirements, Türkçe README ve otomatik testler teslim edilmiştir.
- Terk edilmiş deneme kodu, kullanılmayan adapter/API varsayımları ve test sırları teslimden çıkarılmıştır.
- Pilot raporu gerçek ölçüm ve sonuç içerir veya pilotun yapılmadığını açıkça belirtir. Gerçek pilot başarıyla tamamlanmadan üretime hazır denmez.

---

## Sources and Research

- [cPanel UAPI introduction](https://api.docs.cpanel.net/cpanel/introduction): UAPI çağrı yapısı, güvenli cPanel portu ve panel HTML uçlarının kullanılmaması; KTD4.
- [Guide to API Authentication](https://api.docs.cpanel.net/guides/guide-to-api-authentication/): kullanıcı adı/şifrenin HTTP başlığıyla kullanılabildiği ve sağlayıcı güvenlik politikaları; KTD4.
- [File Manager](https://docs.cpanel.net/cpanel/files/file-manager/): dosya/home ve izin işlemleri bağlamı; bunun arayüz belgesi olması otomatik olarak eşdeğer UAPI desteği kanıtlamaz; KTD3–KTD4.
- [How to Configure Your SFTP Client](https://docs.cpanel.net/knowledge-base/ftp/how-to-configure-your-sftp-client/): SSH portu/kullanıcısı ve SFTP'nin FTP'den ayrı olması; KTD2–KTD3.
- [Destek makalesi 1500001449702](https://support.cpanel.net/api/v2/help_center/en-us/articles/1500001449702.json): resmî JSON içeriği `mail`, `etc/DOMAIN/passwd` ve `etc/DOMAIN/shadow` konumlarını doğrular; KTD9.
- [Destek makalesi 360052736334](https://support.cpanel.net/api/v2/help_center/en-us/articles/360052736334.json): resmî JSON içeriği Repair Mailbox Permissions için root/WHM gereğini doğrular; R22 ve U4. HTML sayfaları 403 dönse de JSON içerikleri okunabildi.
- [Resmî UAPI şeması](https://api.docs.cpanel.net/page-data/shared/oas-specifications/cpanel.openapi.yaml.json): kesin home/domain/kota/inode/posta işlevleri ile `Email/add_pop` üzerindeki `password_hash` alternatifi doğrulandı. Sözleşme, uyarılar ve test kapıları: `docs/cpanel-capabilities.md`. Gerçek sunucu uyumluluğu henüz test edilmedi.
