# cPanel to cPanel Transfer

İki cPanel hesabı arasında `public_html`, `etc` ve `mail` klasörlerini taşıyan, Docker Compose ile yerel cihazda çalışan Türkçe aktarım paneli.

Ana ekranda kaynak ve hedef hesap bilgileri girilir, **Aktarımı başlat** seçilir. Her aktarım kullanıcı ve sunucu bilgileriyle ayrı kaydedilir; ilerleme, dosya listesi ve ilgili Drive yedeği geçmişten görülebilir. Farklı hesaplar arka arkaya başlatılabilir; aynı hedef hesaba çakışan işler engellenir.

## Çalışan aktarım yolu

```text
Kaynak cPanel → kaynakta şifrelenen arşiv → Google Drive → hedef cPanel
```

Dosya içerikleri panelin çalıştığı cihazdan geçmez. Sunucularda başlatılan işler panel veya yerel internet bağlantısı kapansa da çalışmaya devam eder. Panel geri açıldığında hesap bilgileri yeniden girilerek durum alınabilir.

Bu sürüm SSH üzerinden kontrol ve Drive üzerinden şifreli arşiv aktarımı uygular. Doğrudan rsync, FTP ve SFTP veri aktarım motorları içermez. MySQL, WHM, root ve DNS işlemleri kapsam dışıdır. Veritabanına bağlı bir sitenin yalnızca dosyalarını taşımak siteyi bütünüyle çalışır hale getirmez.

## Gereksinimler

- Yerel cihazda çalışan Docker ve Docker Compose v2.
- Her iki cPanel hesabında kullanıcı düzeyinde SSH erişimi; `python3` (3.6 veya üzeri), `gpg` ve `uapi` komutları.
- Hosting sunucularından Google Drive'a HTTPS çıkışı. Sistem `rclone` komutu yoksa uygulama Linux x86_64 için sabit sürümü özel iş dizinine indirir ve indirme özetini kontrol eder.
- Kaynak ve hedefte yeterli hesap kotası, fiziksel disk alanı ve inode; seçilen klasörlere erişim ve hedefe yazma izni.
- Operatörün hazırladığı Google Drive bağlantısı ve güvenilmiş SSH sunucu anahtarları.

## Kurulum

```sh
git clone https://github.com/kastabala/cpanel_to_cpanel_transfer_awesome.git
cd cpanel_to_cpanel_transfer_awesome
docker compose up -d --build app
```

Panel: <http://127.0.0.1:8090> · Teknik ayarlar: <http://127.0.0.1:8090/settings>

Compose projesi `cpanel-migration-mvp` adıyla çalışır ve yalnızca `127.0.0.1:8090` adresine bağlanır. Port kullanımda ise önce çakışmayı çözün; mevcut başka servisleri durdurmayın. Google dönüş adresi de bu portu kullandığından portu tek başına değiştirmeyin.

### Operatörün ilk hazırlığı

Bu sürüm mevcut operatör kurulumu için hazırlanmıştır. Yeni bir kurulumda aşağıdaki iki hazırlık gerekir; Drive klasörünü ana ekrandan seçen genel bir kurulum sihirbazı bulunmaz.

1. Her sunucunun SSH kimliğini güvenilir bir kanaldan doğrulayın ve `app/known_hosts` dosyasını OpenSSH biçiminde güncelleyin. Bağlantıda kullanılacak IP veya alan adı kayıtla eşleşmelidir; özel portlar `[sunucu]:port` biçimini kullanır. Depodaki önceki kayıtlar yeni sunucuya güven kanıtı sayılmaz. Bilinmeyen veya değişmiş anahtar otomatik kabul edilmez.
2. Drive API erişimi olan bir Google OAuth istemcisi hazırlayın. Uygulama masaüstü istemcisi ve `http://127.0.0.1:8090/oauth/callback` dönüş adresiyle çalışır. İstemci kimliği ve sırrını yalnızca **Teknik ayarlar → Google bağlantısını kur** alanına girin; dosyaya veya Git'e yazmayın.
3. Google ile bağlanıp yalnızca `drive.file` iznini verin. **Aktarım alt klasörünü oluştur** düğmesiyle uygulamanın kendi klasörünü oluşturun. Bu klasörü Google Drive arayüzünden onaylanan üst klasöre taşıyın.
4. `app/main.py` içindeki `validate_drive` işlevinin üst klasör kontrolü mevcut kuruluma sabittir. Yeni operatör kurulumunda buradaki üst klasör kimliğini kendi onaylanan Drive klasörünüzün kimliğiyle değiştirin; kontrolü kaldırmayın. Dosyaları değiştirdikten sonra `docker compose up -d --build app` çalıştırın ve Google bağlantısını yeniden kurun.

SSH anahtarı veya Drive hazırlığı tamamlanmazsa aktarım yazma aşamasına geçmez. Standart dışı SSH portları teknik sayfadan kullanılabilir; sade ana ekran port 22 kullanır.

## Günlük kullanım

1. Kaynak ve hedef sunucu adreslerini, cPanel kullanıcı adlarını ve şifrelerini girin.
2. **Aktarımı başlat** seçeneğine basın. Uygulama erişimi ve kapasiteyi kontrol eder, yedeği gönderir, hedefte ayrı alana alır ve doğrular. Çakışma yoksa dosyaları hedefe yerleştirir ve postaları karşılaştırır.
3. Geçmişteki satırdan ilerlemeyi ve sonucu izleyin. Liste beş saniyede bir güncellenir; son güncelleme saati gösterilir. Bağlantı kesilirse eski kayıtların gösterildiği belirtilir. Sonraki hesap için bilgileri değiştirip yeni bir aktarım başlatın.
4. **Dosyalar** ile kaynağın kayıtlı dosya listesini sayfa sayfa açın. Hedefte yerleştirme tamamlandığında liste doğrulanan dosyalar olarak etiketlenir. Listeyi yeniden açmak veya bağlantıyı geri almak için şifreler tekrar istenir.
5. **Drive'da aç** bağlantısı ilgili yedek klasörüne gider. Yedek adı tarih, kaynak/hedef kullanıcıları, sunucular ve benzersiz aktarım kimliğini içerir; `backup.json` aynı eşlemeyi yedekte tutar.

Sunucu adresleri hatırlanır. Kullanıcı adları ve sunucular aktarım geçmişinde tutulur; cPanel şifreleri kalıcı saklanmaz. Google bağlantısı uygulama yeniden başlatılınca tekrar kurulabilir veya teknik sayfada kayıtlı aktarımın hesap bilgileriyle geri alınabilir. Kaynak erişilemiyorsa aynı aktarımın eşleşen hedef hesabındaki bağlantı kaydı denenir.

## Veri koruması ve sonuçlar

- Gizli dosyalar envantere dahildir. Dosya izinleri korunur; kaynak UID/GID değerleri hedef hesaba körlemesine uygulanmaz.
- Dosyalar ve arşiv SHA-256 özetleriyle doğrulanır. Seçilen klasörlerin dışına çıkan sembolik bağlar ve özel dosyalar reddedilir.
- Hedefte silme yapılmaz. Farklı mevcut içerik çakışma olarak durdurulur; otomatik üzerine yazılmaz. Posta kimlik dosyaları hedef cPanel hesabına uygun biçimde oluşturulur.
- Kaynak canlıysa aktarım sırasında değişen dosyalar işi engelleyebilir. Kesin geçiş öncesinde kaynakta yazmaları durdurmak ve son kontrolü yapmak operatörün sorumluluğundadır.
- **Tamamlandı**, dosya doğrulaması ile kaynak/hedef posta klasörlerinin mesaj sayısı ve boyut karşılaştırmasının geçtiğini belirtir. Şifreyle posta girişi ve yeni mesaj teslimi ayrı kontrollerdir; DNS değişikliği yapılmaz.
- Posta biçimi uyuşmazlığı (`maildir` / `mdbox`) otomatik dönüştürülmez. Mevcut veriyi etkileyebilecek düzeltmeler teknik inceleme gerektirir.

Kota, izin veya veri güvenliği doğrulanamıyorsa hedefe yazılmaz. Dosyanın Drive'a yüklenmesi tek başına başarılı aktarım sayılmaz.

## Kesinti, çakışma ve bakım

| Durum | Yapılacak işlem |
|---|---|
| Panel veya internet kapandı | Geçmişten **Durumu al** seçin ve aynı hesap bilgileriyle bağlanın. Çalışan iş yeniden başlatılmaz. |
| Başlatma yarım kaldı | **Durumu al** güvenli olduğu doğrulanan eksik tarafı başlatabilir. İlerlemiş fakat durmuş işler teknik inceleme ister. |
| Dosya çakışması veya posta farkı | Teknik sayfada ilgili aktarım kimliğiyle sonucu inceleyin. Mevcut hedef verileri otomatik silmeyin. |
| Durduruldu | Uzak durumunu tekrar kontrol edin; durdurma isteği anlık iptal veya otomatik geri alma değildir. |
| SSH kimliği değişti | Sağlayıcıdan doğrulayın, güven kaydını güncelleyin ve uygulamayı yeniden oluşturun. |
| Aktarım geçmişi okunamıyor | Yeni iş başlatmadan önce kayıt dosyasını yedekten kurtarın; güvenlik kontrolünü atlamayın. |

Yerel `settings` adlı Compose volume'u adresleri, aktarım geçmişini ve Drive klasör eşlemesini tutar. `docker compose down` bu volume'u korur; **`docker compose down -v` geçmişi siler**. Yedeklerini alırken bu kayıtların kullanıcı/sunucu bilgileri içerdiğini dikkate alın.

Hosting tarafındaki `~/.cpanel-migration/<aktarim-kimligi>/` alanı geçici arşiv, doğrulama kayıtları, Drive erişim belirteci ve hedefte çözme anahtarı içerebilir. Otomatik temizleme yoktur. Kurtarma ihtiyacı kalmadığında yalnızca ilgili işi seçerek temizleme ve Google erişimini iptal etme operatörün sorumluluğundadır. Hedef çözme anahtarı kaybolursa Drive'daki şifreli arşiv tek başına yeterli değildir.

## Geliştirme ve doğrulama

```sh
docker compose build app
docker run --rm --network none -e DATA_DIR=/tmp/transfer-tests \
  -v "$PWD/app:/app/app:ro" -v "$PWD/tests:/tests:ro" \
  cpanel-migration-mvp-app:latest python -m unittest discover -s /tests
```

36 Python testi; geçmiş, hesap eşleşmesi, eşzamanlı durum güncellemeleri, kesinti sonrası toparlanma, hedef çakışması, posta korumaları ve eski sayfanın güvenlik anahtarını yenilemesini sınar. Uzak bağlantılar testlerde taklit edilir; bunlar gerçek sunucu aktarımının yerine geçmez.

İstemcideki otomatik güncelleme, başlatma göstergesi, kapasite hatası ve güvenli tekrar denemeyi sınayan yedi test Node.js'in yerleşik test çalıştırıcısıyla çalışır (geliştirme için Node.js 18 veya üzeri; ek paket gerekmez):

```sh
node --test tests/frontend.test.cjs
```

Bir gerçek hesap pilotunda dosya doğrulaması, 572 mesajın kaynak/hedef eşleşmesi ve cPanel SSO üzerinden webmail erişimi doğrulandı. Yeni kurulumlarda aynı sonuç garanti edilmez. Posta kutusunun kendi şifresiyle giriş ve yeni mesaj teslimi pilotta doğrulanmış sayılmaz.

Sorun bildirimlerine şifre, OAuth sırrı, belirteç, posta içeriği, şifre özeti veya özel anahtar eklemeyin. Yerel iş kayıtlarını ve gerçek hesaplara ait operasyon notlarını depoya göndermeyin.
