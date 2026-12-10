# cPanel MVP - API ve E-posta Yetenekleri

Belge kontrol tarihi: 2026-12-09. Yalnızca resmî belgeler incelendi; gerçek cPanel hesabına bağlanılmadı.
Bu belge uygulama planındaki KTD4 ve KTD9'u destekler; sunucu uyumluluk testi değildir.

## UAPI Sozlesmesi

Taban adres `https://HOST:2083/execute/Module/function`; kimlik doğrulama HTTP `Authorization: Basic` başlığındadır.
TLS doğrulaması açık kalır; farklı hosta yönlendirmede kimlik bilgileri iletilmez.
HTTP 200 tek başına başarı değildir: `result.status`, `result.errors` ve gereken `result.data` alanları değerlendirilir.

| Kontrol | Resmî UAPI işlevi | Kullanılacak alanlar / davranış |
| --- | --- | --- |
| Home ve hesap yapılandırması | `Variables/get_user_information` | `result.data.home`, `user`, `domain`, `mailbox_format`; `name-0`, `name-1` gibi parametrelerle yalnızca gereken değişkenler istenir. |
| Domain listesi | `DomainInfo/list_domains` | `main_domain`, `addon_domains`, `parked_domains`, `sub_domains`; boş cevap yetki sorunundan da kaynaklanabilir. |
| Domain/home eşlemesini çapraz kontrol | `DomainInfo/single_domain_data` | `domain` girdisi; `homedir`, `documentroot`, `user`; alias için doğrudan çağrı desteklenmez. |
| Hesap disk/inode kotası | `Quota/get_quota_info` | `inode_limit`, `inodes_used`, `inodes_remain`, `megabyte_limit`, `megabytes_used`, `megabytes_remain`, `under_inode_limit`, `under_megabyte_limit`, `under_quota_overall`. |
| Aktarım yapılan sunucunun yerel kotası | `Quota/get_local_quota_info` | `byte_limit`, `bytes_used`, `inode_limit`, `inodes_used`; byte cinsindedir ve bazı değerler hemen güncellenmez. |
| E-posta hesap listesi | `Email/list_pops` | Kaynakta `no_validate=1` ile doğrulama/onarım yan etkisi istenmez; hedefte normal doğrulama yapılır. `skip_main=1` domain posta kutularını ayırır; ana cPanel hesabı hedefte yeniden oluşturulmaz. |
| Eksik hedef posta kutusu | `Email/add_pop` | `email`, `domain`, `password_hash`, kaynakla uyumlu `quota`; `send_welcome_email=0`, `skip_update_db=0`. Yalnızca eksik hedef posta kutusunda ve aşağıdaki güvenlik koşullarıyla kullanılır. |
| Bilinen posta kutusu şifresi kontrolü | `Email/verify_password` | `email` ve düz `password`; sonuç `result.data` içinde 1/0. Hash bu işlevde şifre yerine kullanılamaz. |

### Hata ve sinir anlamlari

- `Variables/get_user_information` tüm yapılandırma istenirse iletişim bilgileri ve token gibi gereksiz hassas alanlar da döndürebilir. Ham cevap kaydedilmez; gereken alanlar açıkça seçilir.
- `DomainInfo/list_domains` izin hatasında hata mesajı vermeden bütün alanları boş döndürebilir. Bu, domain uyumluluğu PASS değildir.
- Kota alanlarında `0` / `0.00`, sınırsız kota **veya kapalı sunucu kotası** anlamına gelebilir. Eksik alan veya bu belirsiz sıfırlar yeterli fiziksel disk/inode bulunduğunu kanıtlamaz; gereken kapasite doğrulanamıyorsa BLOCKED olur.
- `Quota/get_local_quota_info`, işlem yapılan dosya sunucusunu temsil etmelidir. API ve dosya bağlantısı farklı düğümlere gidiyorsa eşleşme doğrulanmadan bu sayı kullanılmaz.
- `Email/list_pops`, `Email/add_pop` ve `Email/verify_password`, Receive Mail rolü kapalıysa kullanılamaz.
- SFTP/FTPS kökü, API'nin bildirdiği gerçek home ile güvenli eşlenmelidir; yalnızca aynı görünen dizin adı kanıt değildir.

## Sifre Hash Aktarimi

**Resmî olarak desteklenen bir yol var:** `Email/add_pop`, yeni posta kutusu oluştururken `password` yerine `password_hash` kabul eder.
İkisi aynı çağrıda gönderilemez.
Şemada `password` zorunlu işaretlenmiş olsa da `password_hash` açıklaması açıkça bunun alternatif olduğunu söyler; istemci bu sebeple sahte veya yeni şifre üretmez.

Bu işlev bir hosting/cPanel hesabı oluşturmaz; zaten mevcut hedef cPanel hesabı altında kaynakta bulunan posta kutusunu tanıtır.
cPanel genel hesap oluşturma için `UserManager/create_user` işlevini önerir; ancak burada doğrulanan mevcut hash girdisi `Email/add_pop` üzerindedir.
Belge, `Email/add_pop` ile Reset Password özelliği arasında uyumsuzluk uyarısı da içerir; MVP yeni bir şifre kurtarma akışı kurmaz.

### Uygulanacak sinirli akis

1. Kaynak hesap listesi ve `home/etc/DOMAIN/shadow` içindeki ilgili hash yalnızca bellekte okunur; kaynak `passwd` dosyasındaki UID/GID ve mutlak home yolları hedefe aynen uygulanmaz.
2. Domain, posta saklama biçimi, hedef hesap limitleri ve sağlayıcının kabul ettiği hash biçimi karşılaştırılır. Biçim/prefix eşleşmesi tek başına doğrulanmış oturum açma değildir.
3. Eksik hedef posta kutusu için, seçili `etc` kapsamı içinde `Email/add_pop` kullanılır. API'nin ortak yapılandırma dosyalarında yapacağı değişiklikler de mevcut yedek/onay kuralına tabidir.
4. Mevcut hedef posta kutusu yeniden oluşturulmaz; farklı hedef hash'i otomatik değiştirilmez. Bu çakışma BLOCKED olur, şifre sıfırlama veya düz şifre isteyen `Email/passwd_pop` ile aşılmaz.
5. API'nin hedefe özgü oluşturduğu UID/GID, home ve önbellek kayıtları kaynak `etc` dosyalarıyla körlemesine ezilmez. Kalan `etc` verileri de hesap bazlı çakışma/izin denetiminden geçer; uyarlanması gereken dosyanın birebir SHA-256 eşitliği PASS olarak sunulmaz.
6. Hedef hesap listesi, korunan hash değeri, izinler ve mesaj bütünlüğü ayrıca doğrulanır. Bilinen düz posta kutusu şifresi yoksa gerçek kimlik doğrulama NOT VERIFIED kalır.

`etc` seçili değilse e-posta hesabı oluşturma veya hash yazımı yapılmaz; `mail` kopyası hedefteki hesaplarla ayrıca karşılaştırılır.
Sır içeren `password_hash` veya düz parola URL/query içine konmaz; doğrulanmış HTTPS POST gövdesi kullanımı sentetik/gerçek hedefte kanıtlanmadan bu çağrılar açılmaz.
İncelenen OpenAPI şeması bu işlevleri GET/query olarak gösterir; bu araştırma POST kabulünü çalışma zamanı açısından doğrulamaz. Gövde kabul edilmiyorsa sırları URL'ye taşıyan geri dönüş yolu yoktur: BLOCKED.

## Resmi Destek Makalelerinin Sonucu

- Makale **1500001449702**, posta verilerini `home/mail/DOMAIN/MAILUSER/`, kullanıcı metadatasını `home/etc/DOMAIN/passwd`, hash'leri `home/etc/DOMAIN/shadow` altında tanımlar.
- Makale **360052736334**, migrasyon sonrası yanlış sahiplik/izinlerin gönderme-almayı bozabileceğini ve WHM'deki Repair Mailbox Permissions işleminin root oturumu gerektirdiğini belirtir.
- Uygulama root/WHM onarımı yapmaz. Hesap yetkileriyle düzeltilemeyen hata BLOCKED olur.
- Hash türü için `Email/add_pop` belgesi `/etc/sysconfig/authconfig` dosyasını referans verir. Bu yol home dışındadır ve her sistemde varlığı/erişimi garanti edilmez; MVP bunu okumaya veya değiştirmeye dayanmaz. Gerekli bilgi sağlayıcıdan veya gerçek uyumluluk testinden elde edilir.

## Kapanan ve Acik Kalan Noktalar

**Belge düzeyinde kapandı:** Kesin UAPI işlevleri/alanları, disk ve inode desteğinin varlığı, hash'le yeni posta kutusu oluşturma yolu ve root gerektiren izin onarımının sınırı.

**Gerçek ortam kapıları:** İki sunucunun bu işlevlere izin vermesi, yeterli kota/kapasite bilgisi vermesi, hash biçimini kabul etmesi, sır içermeyen URL ile güvenli gövde çağrısını kabul etmesi ve hedefte çalışan posta doğrulaması.
Bunlar belge araştırmasıyla PASS yapılamaz; mevcut preflight, sentetik test ve pilot içinde doğrulanır. Yeni özellik gerektirmez.

## Kaynaklar

- [Resmî UAPI şemasının site veri kaydı](https://api.docs.cpanel.net/page-data/shared/oas-specifications/cpanel.openapi.yaml.json): `definition.paths` üzerinden işlevler ve cevap alanları incelendi.
- [Username and Password Authentication](https://api.docs.cpanel.net/guides/guide-to-api-authentication/guide-to-api-authentication-username-and-password-authentication): HTTPS ve Authorization başlığı. Örneklerde TLS doğrulamasını kapatan kodlar vardır; MVP bunları uygulamaz.
- [Variables/get_user_information](https://api.docs.cpanel.net/openapi/cpanel/operation/get_user_information/)
- [Quota/get_quota_info](https://api.docs.cpanel.net/openapi/cpanel/operation/get_quota_info/)
- [Quota/get_local_quota_info](https://api.docs.cpanel.net/openapi/cpanel/operation/get_local_quota_info/)
- [DomainInfo/list_domains](https://api.docs.cpanel.net/openapi/cpanel/operation/list_domains/)
- [DomainInfo/single_domain_data](https://api.docs.cpanel.net/openapi/cpanel/operation/single_domain_data/)
- [Email/list_pops](https://api.docs.cpanel.net/openapi/cpanel/operation/list_pops/)
- [Email/add_pop](https://api.docs.cpanel.net/openapi/cpanel/operation/add_pop/)
- [Email/verify_password](https://api.docs.cpanel.net/openapi/cpanel/operation/verify_password/)
- [Where is email data stored?](https://support.cpanel.net/hc/en-us/articles/1500001449702) — [erişilebilen resmî JSON içeriği](https://support.cpanel.net/api/v2/help_center/en-us/articles/1500001449702.json).
- [How to Fix Mailbox Permissions using WHM](https://support.cpanel.net/hc/en-us/articles/360052736334) — [erişilebilen resmî JSON içeriği](https://support.cpanel.net/api/v2/help_center/en-us/articles/360052736334.json).
