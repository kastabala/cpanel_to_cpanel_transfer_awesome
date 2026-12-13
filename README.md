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

Panel: <http://127.0.0.1:8090> · Teknik ayarlar: <http://127.0.0.1:8090/settings>. Eski önizleme adresi <http://127.0.0.1:8091> aynı panele yönlendirir.

### Arayüz geliştirme

Bu projedeki tüm arayüz çalışmaları **shadcn/ui UI SDK Nova** kullanır. Aktarımlar ve Teknik ayarlar aynı React/Vite paketini paylaşır. Bileşen ekleme, tema, proje içi beceriler ve doğrulama adımları için [UI SDK geliştirme kılavuzuna](docs/ui-sdk.md) bakın.

Docker arayüz paketini otomatik derler. Yerelde Node.js 22 ile `npm --prefix frontend ci` ve `npm --prefix frontend run build` çalıştırarak paketi oluşturabilirsiniz.

Arşivleme sırasında kaynak değişirse panel en fazla üç deneme yapar. Dosyalar değişmeye devam ederse yoğun yazım durduktan sonra aktarım listesindeki **Tekrar dene** düğmesini kullanın.

### Arka planda çalıştırma

Komutları `docker-compose.yml` dosyasının bulunduğu proje klasöründe çalıştırın.

| İşlem | Komut |
|---|---|
| Kur veya kod güncellemesinden sonra yeniden oluştur | `docker compose up -d --build --no-deps app` |
| Mevcut sürümü arka planda başlat | `docker compose up -d --no-deps app` |
| Servis ve sağlık durumunu gör | `docker compose ps app` |
| Uygulama günlüğünü gör | `docker compose logs --tail 100 app` |
| Bakım için durdur | `docker compose stop app` |

`-d` ile terminal veya tarayıcı kapansa da panel çalışır. `restart: unless-stopped` sayesinde Docker motoru yeniden açıldığında servis geri gelir. Mac açıldığında da çalışması için Docker Desktop'ı oturum açılışında başlatacak şekilde ayarlayın. Panel, cihaz ve Docker motoru çalışırken erişilebilir. Servisi elle durdurduysanız tekrar başlatma komutunu kullanın.

### İsteğe bağlı SSH proxy

Kaynak SSH'ye doğrudan erişilemiyorsa, erişim izni olan bir ağdaki güvenilir SOCKS5 proxy'yi projenin yerel `.env` dosyasında tanımlayın:

```dotenv
MIGRATION_SSH_PROXY_URL=socks5://proxy.example.com:1080
MIGRATION_SSH_PROXY_HOSTS=192.0.2.10
```

`MIGRATION_SSH_PROXY_HOSTS` virgülle ayrılmış IP veya sunucu adlarını kabul eder. Panelde girdiğiniz adresle aynı değeri kullanın. Docker Desktop'ta Mac üzerinde erişilebilir bir proxy için `proxy.example.com` yerine `host.docker.internal` kullanabilirsiniz.

`docker compose up -d --build --no-deps app` ile ayarı uygulayın. Proxy yalnızca seçili sunucuların SSH kontrol trafiğini taşır. Sunucu anahtarı kontrolü ve Drive üzerinden aktarım sürer. Proxy bağlantısı kesilirse uzak işlem devam eder ve panel yeniden bağlanmayı dener. Proxy erişimini değiştirirken mevcut işi yeniden başlatmanız gerekmez. Proxy ayarlarını ve erişim bilgilerini depoya eklemeyin.

Mac'te `scripts/macos_ssh_proxy.py` tek bir IPv4 adresinin SSH portuna izin veren yerel bir proxy çalıştırır. Örnek: `python3 scripts/macos_ssh_proxy.py --source-ip 192.0.2.10 --interface en0 --port 11080`. Örnek adresi ve ağ arabirimini kendi değerlerinizle değiştirin. Compose adresi `socks5://host.docker.internal:11080` olur. Sürekli kullanım için komut kullanıcı oturumundaki bir LaunchAgent olarak çalıştırılabilir. Panel konteyneri yeniden oluşturulduysa çalışan uzak işi **İzlemeyi bağla** ile yeniden izleyebilirsiniz.

Mac'te seçili bir Tailscale çıkış düğümü üzerinden kaynak SSH'ye ulaşmak için proxy'yi `--interface default` ile çalıştırın. Proxy bu ayarda Mac'in etkin ağ rotasını kullanır.

Cloudflare WARP yalnızca **Local Proxy** modundaysa Docker Desktop için `socks5://host.docker.internal:40000` kullanılabilir. Büyük SSH anahtar değişimi paketleri bu yolda kesiliyorsa ve kaynak ED25519 sunucu anahtarı kullanıyorsa `MIGRATION_SSH_PROXY_COMPACT_KEX=1` ayarı, yalnızca proxy bağlantılarında daha kısa bir algoritma listesi gönderir.

Compose projesi `cpanel-migration-mvp`, yerel `127.0.0.1` adresinde 8090 ve 8091 portlarını kullanır. Google OAuth dönüşü 8090 üzerinden çalışır. Servis yeniden başladığında geçmiş korunur ve panel şifreli kaydı kullanarak Google Drive bağlantısını yeniler. Google erişimi iptal edilmişse veya uzak işi yeniden izlemek gerekiyorsa **Teknik ayarlar** üzerinden yeniden bağlanın.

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
4. **Dosyalar** ile kaynağın kayıtlı dosya listesini sayfa sayfa açın. Hedefte yerleştirme tamamlandığında liste doğrulanan dosyalar olarak etiketlenir. Panel yalnızca dosya envanterini saklar. Dosya listesini ve kayıtlı durumu açmak için şifre gerekmez.
5. **Drive'da aç** bağlantısı ilgili yedek klasörüne gider. Yedek adı tarih, kaynak/hedef kullanıcıları, sunucular ve benzersiz aktarım kimliğini içerir; `backup.json` aynı eşlemeyi yedekte tutar.

Sunucu adresleri hatırlanır. cPanel şifreleri tekrar deneme ve izleme için bu cihazda şifreli saklanır. Kayıt ve şifreleme anahtarı ayrı Docker birimlerindedir. Aktarım silinince bağlantı kaydı da silinir. Google bağlantısı uygulama yeniden başlatılınca tekrar kurulabilir veya teknik sayfada kayıtlı aktarımın hesap bilgileriyle geri alınabilir. Kaynak erişilemiyorsa aynı aktarımın eşleşen hedef hesabındaki bağlantı kaydı denenir.

## Tamamlanmış bir aktarımı yedekten tekrarlama

**İlk hedefi kapatmadan önce** `~/.cpanel-migration/<ilk-aktarım-kimliği>/` dizinini ve içindeki GPG özel anahtarını koruyun. Mevcut sürümde Drive arşivi tek başına kurtarma sağlamaz. [Yerel ve Drive anahtar kopyaları için çözüm notu](docs/solutions/drive-yedeklerinde-anahtar-kurtarma.md) yeni yedeklere uygulanacak koşulları açıklar.

1. Geçmişte tamamlanan ilk aktarımda **Yedekten tekrar aktar** seçin. Yedeğin adını, Drive klasörünü, ilk aktarım tarihini, boyutunu ve klasörlerini kontrol edin. Panel eski yedeği kullanır. Kaynağa bağlanmaz ve sonradan değişen dosyaları kaynaktan almaz.
2. İlk hedef varsayılan olarak seçilir. İlk hedefte özgün aktarım dizini ve GPG özel anahtarı durmalıdır. Kayıtlı şifre yoksa ilk hedef hesabının güncel şifresini panele girin. Panel, aynı yedeğe bağlı denemenin şifreli bağlantı kaydı durduğu ve hesap ile SSH sunucu kimliği eşleştiği sürece doğrulanmış şifreyi sonraki denemelerde kullanır. SSH kimliği güvenilir olmayan sunuculara veya ilk kaynak hesabına işlem yapılamaz.
3. **Farklı hedef kullan** seçildiğinde iki hesabın da erişilebilir olması gerekir. İlk hedefte GPG `--show-only-session-key`, yeni hedefte `--override-session-key-fd` desteği aranır. İki hesap da şifreli arşivi Drive’dan indirir. İlk hedef yalnızca bu arşivin oturum anahtarını yeni hedefin geçici anahtarına şifreler. İlk özel anahtar ilk hedefte kalır.
4. Hazırlığı yalnızca güvendiğiniz hesaplar için onaylayın. Kısa süreli `drive.file` erişimi uygulamanın diğer dosyalarını da kapsayabilir. Seçili hedef özel dizinde açılan verilere erişebilir. Panel Drive nesnelerini ve arşiv özetini doğrular, yedeği hazırlatır ve yeni bir geçmiş satırı açar. Hazırlık onayı yayına izin vermez.
5. Yeni satırdan **Planı incele** seçin. Eklenecek ve korunacak dosyaları, posta kutularını, biçimi ve kotaları inceleyin. Yeni posta, kısmi posta deposu, farklı dosya veya belirsiz doğrulama tüm yayını engeller. Posta birleştirilmez. Engeli giderdikten sonra **Yeniden kontrol et** ile yeni bir plan hazırlayın. Hedefi değiştirmek için önce **Denemeyi durdur** seçin ve durduğunu doğruladıktan sonra ilk kayıttan yeni deneme açın.
6. Hedefte posta teslimini ve diğer yazmaları durdurun ve yayın boyunca kapalı tutun. Panel dışarıdan yazmayı durduramaz. Bu koşulu sağlayamıyorsanız yayını onaylamayın. Onaydan sonra Drive sürümü ve hedef yeniden kontrol edilir. Değişiklik varsa plan geçersiz olur. Yayın eksikleri ekler ve sonucu ilk aktarımın posta karşılaştırmasıyla birlikte doğrular.

Bağlantı koparsa denemede **Yeniden bağlan** seçin. Panel sonucu sorgular. Belirsiz sonuçta hedef ayrılmış kalır. **Sonucu doğrula** yarım yayını tekrarlamaz. Kısmi değişiklikler kesinleştikten sonra incelemeyi kapatırsanız deneme başarısız olarak kalır. Otomatik geri alma yapılmaz.

İlk aktarımın altında **Tekrar aktarımlar** bölümünü açın. Denemeler en yeniden en eskiye sıralanır. **Yayın engellendi** durumunda geçici kopyalar temizlenmişse doğrudan **Sil** seçeneğini kullanabilirsiniz. Düğme kapalıysa yanındaki açıklamayı izleyin.

**Sil** yalnızca seçtiğiniz denemeyi ve ona ait kayıtlı bağlantıyı kaldırır. Başka kayıtlı bağlantı yoksa sonraki denemede şifre gerekebilir. İlk aktarım ve ortak Drive yedeği korunur. Bağlı denemeler varken ilk kayıt silinemez. İlk kaydı sonradan silmek Drive yedeğini de çöp kutusuna taşır.

## Veri koruması ve sonuçlar

- Gizli dosyalar envantere dahildir. Dosya izinleri korunur; kaynak UID/GID değerleri hedef hesaba körlemesine uygulanmaz.
- Dosyalar ve arşiv SHA-256 özetleriyle doğrulanır. Seçilen klasörlerin dışına çıkan sembolik bağlar ve özel dosyalar reddedilir.
- Hedefte silme yapılmaz. Farklı mevcut içerik çakışma olarak durdurulur; otomatik üzerine yazılmaz. Posta kimlik dosyaları hedef cPanel hesabına uygun biçimde oluşturulur.
- Kaynak canlıysa aktarım sırasında değişen dosyalar işi engelleyebilir. Kesin geçiş öncesinde kaynakta yazmaları durdurmak ve son kontrolü yapmak operatörün sorumluluğundadır.
- **Tamamlandı**, dosya doğrulaması ile kaynak/hedef posta klasörlerinin mesaj sayısı ve boyut karşılaştırmasının geçtiğini belirtir. Şifreyle posta girişi ve yeni mesaj teslimi ayrı kontrollerdir; DNS değişikliği yapılmaz.
- Doğrulama tamamlanınca panel Drive yedeğini kontrol eder ve hedefteki indirilen şifreli arşivi ve doğrulama kopyasını otomatik temizler. Doğrulamayı geçemeyen aktarımın kopyaları devam işlemi için korunur.
- Hedef posta alanı boşsa ve tek çakışma posta biçimiyse uygulama mevcut ayarı ve boş posta indekslerini yedekler, ardından kaynak biçimini otomatik uygular. Hedefte posta hesabı veya veri varsa biçim değişikliği durdurulur.
- Yeni posta kutusunda kaynak kota hedef sınırını aşıyorsa uygulama yedek yüklenmeden önce kullanımı doğrular. Veri sığıyorsa hedef sınırını otomatik uygular ve sonuçta gösterir. Veri sığmıyorsa veya kullanım doğrulanamıyorsa aktarım durur.

Kota, izin veya veri güvenliği doğrulanamıyorsa hedefe yazılmaz. Dosyanın Drive'a yüklenmesi tek başına başarılı aktarım sayılmaz.

## Kesinti, çakışma ve bakım

| Durum | Yapılacak işlem |
|---|---|
| Panel veya internet kapandı | **Durumu al** kayıtlı durumu yükler. Uygulama yeniden başladıysa uzak sunucuları yeniden sorgulamak için teknik ayarlarda hesap bilgilerini kullanın. |
| Başlatma yarım kaldı | **Başlatmayı tamamla** ile hesap bilgilerini girin. Uygulama yalnızca güvenli olduğu doğrulanan eksik tarafı başlatabilir. |
| Aktarım başarısız veya durduruldu | Hatayı giderip **Tekrar dene** seçin. Güvenli aşamalarda aynı aktarım kaydı kullanılır. Kayıtlı şifreler yeniden kullanılır. Şifre değiştiyse **Şifreleri güncelle** seçeneğini kullanın. |
| Önceki aktarım posta biçimi farkında durmuş | **Yedekten devam et** seçin. Hedef posta alanı boşsa uygulama mevcut ayarı yedekler ve hazır arşivden devam eder. |
| Yerleştirme yarım kaldı | **Yedekten devam et** mevcut arşivi yeniden doğrular. Hedefteki aynı dosyaları korur ve eksik dosyaları yerleştirir. Güvenle çözülemeyen farkların yolu listede gösterilir. |
| Posta doğrulaması başarısız | Teknik sayfada ilgili aktarım kimliğiyle posta karşılaştırmasını inceleyin. |
| Durduruldu | Uzak durumunu tekrar kontrol edin; durdurma isteği anlık iptal veya otomatik geri alma değildir. |
| SSH kimliği değişti | Sağlayıcıdan doğrulayın, güven kaydını güncelleyin ve uygulamayı yeniden oluşturun. |
| Aktarım geçmişi okunamıyor | Yeni iş başlatmadan önce kayıt dosyasını yedekten kurtarın; güvenlik kontrolünü atlamayın. |

Yerel `settings` adlı Compose volume'u adresleri, aktarım geçmişini, Drive klasör eşlemesini ve şifreli bağlantı kayıtlarını tutar. Şifreleme anahtarı ayrı `credential-key` volume'undadır. `docker compose down` bu birimleri korur. **`docker compose down -v` geçmişi, kayıtlı bağlantıları ve anahtarı siler.** Birimleri yedeklerken ayrı saklayın.

Hosting tarafındaki `~/.cpanel-migration/<aktarim-kimligi>/` alanı geçici arşiv, doğrulama kayıtları, Drive erişim belirteci ve hedefte çözme anahtarı içerebilir. Geçici kopyaların temizlenmesi özgün anahtarı ve bütün işlem kayıtlarını kaldırmaz. Kurtarma ihtiyacı kalmadığında yalnızca ilgili işi seçerek temizleme ve Google erişimini iptal etme operatörün sorumluluğundadır. Hedef çözme anahtarı kaybolursa Drive'daki şifreli arşiv tek başına yeterli değildir.

## Geliştirme ve doğrulama

```sh
docker compose build app
docker run --rm --network none -e DATA_DIR=/tmp/transfer-tests \
  -v "$PWD/app:/app/app:ro" -v "$PWD/tests:/tests:ro" \
  cpanel-migration-mvp-app:latest python -m unittest discover -s /tests
```

Python testleri aktarım geçmişini, aynı kayıt üzerinden devam etmeyi, kapasite ve posta kontrollerini ve geçici kopyaların temizliğini sınar. Uzak bağlantılar testlerde taklit edilir.

Gerçek GPG testi iki geçici hesapta yapay arşivi açar, yayınlar ve yanlış alıcıyı reddeder. Test imajı üretim imajından ayrıdır.

```sh
docker build -t cpanel-replay-gpg -f tests/Dockerfile.gpg .
docker run --rm --network none -v "$PWD/app:/app/app:ro" -v "$PWD/tests:/tests:ro" cpanel-replay-gpg
```

Ön yüz testleri Node.js 22 ve Playwright Chromium ile gerçek arayüzü açar. API istekleri taklit edilir.

```sh
npm --prefix frontend ci
(cd frontend && npx playwright install chromium)
npm --prefix frontend run check
npm --prefix frontend test
```

Bir gerçek hesap pilotunda dosya doğrulaması, 572 mesajın kaynak/hedef eşleşmesi ve cPanel SSO üzerinden webmail erişimi doğrulandı. Yeni kurulumlarda aynı sonuç garanti edilmez. Posta kutusunun kendi şifresiyle giriş ve yeni mesaj teslimi pilotta doğrulanmış sayılmaz.

Sorun bildirimlerine şifre, OAuth sırrı, belirteç, posta içeriği, şifre özeti veya özel anahtar eklemeyin. Yerel iş kayıtlarını ve gerçek hesaplara ait operasyon notlarını depoya göndermeyin.
