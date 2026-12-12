# cPanel Aktarım

- Yerel paneli `docker compose up -d --build --no-deps app` ile çalıştırın. Diğer Docker servislerine dokunmayın.
- Yeni ekranlarda ve mevcut arayüzde yapılan tüm değişikliklerde **shadcn/ui UI SDK Nova** kullanılması zorunludur. `frontend/components.json` içindeki `ui-sdk-nova` stilini koruyun.
- Arayüze dokunmadan önce depodaki [shadcn](.agents/skills/shadcn/SKILL.md) ve [ui-sdk](.agents/skills/ui-sdk/SKILL.md) becerilerini ve [arayüz geliştirme kılavuzunu](docs/ui-sdk.md) okuyun. UI SDK API'si için kurulu sürümün `frontend/node_modules/@ui-sdk/react/docs/llms.txt` indeksinden ilgili bileşen belgesine gidin.
- Önce `frontend/src/components/ui` altındaki Nova bileşenlerini yeniden kullanın. Eksik bileşenleri `npm --prefix frontend run ui -- add <bileşen>` ile ekleyin. UI SDK primitive'lerini bu ortak katmanda kapsülleyin ve ekranları bu bileşenlerle oluşturun. Başka bir bileşen kütüphanesi veya stil tabanı için kullanıcı onayı alın.
- Ortak renk ve durum token'ları `frontend/src/index.css` içindedir. Arayüz kaynakları `frontend/src` altındadır. `app/static/sdk` derleme çıktısını depoya eklemeyin.
- Dosyalar hosting sunucuları ve yetkili Drive klasörü arasında aktarılır. Panel yalnızca işlemi yönetir. Yalnızca `public_html`, `etc` ve `mail` kapsam içindedir.
- Aktarım şifrelerini yalnızca yerel şifreli bağlantı deposunda tutun. Anahtar ayrı Docker birimindedir. Şifreleri API yanıtlarına, iş kayıtlarına veya günlüklere eklemeyin. Arşiv bütünlüğü, hedef kapasitesi ve çakışma kontrollerini koruyun. Gerçek aktarım için operatör onayı alın.
- Yeni yedekleme akışlarında her arşivin GPG özel anahtarını hem operatörün şifreli deposunda hem de ilgili Drive yedek klasöründe şifreli saklayın. Drive kopyasını açan kurtarma anahtarını ayrı tutun. İki kopyayı da doğrulamadan yedeği hazır saymayın. [Anahtar kurtarma koşulları](docs/solutions/drive-yedeklerinde-anahtar-kurtarma.md) geçerlidir.
- Doğrulama komutları README içindedir.

## Compound Engineering becerileri

- Bir Compound Engineering becerisi başka bir beceriyi çağırdığında ve oturumda ayrı bir beceri çağırma aracı bulunmadığında, hedef becerinin katalogda listelenen `SKILL.md` dosyasını ve gerekli referanslarını okuyun. Hedef akışı aynı oturumda, iletilen mod, dosya yolu ve düzenleme yetkisiyle tamamlayın. Alt ajanları hedef becerinin kendi yönergeleri uyarınca kullanın.
- `ce-plan` zorunlu belge incelemesinde `ce-doc-review` akışına `mode:non-interactive` ve planın tam yolunu iletin. `ce-plan` akışına dönmeden önce `ce-doc-review` sonucunu okuyun. `skill_unreachable` durumunu ancak hedef beceri yüklenemiyor veya akışı başlatılamıyorsa kaydedin. Akış başladıktan sonra oluşan hataları inceleme hatası olarak bildirin.
