# cPanel Aktarım

- Yerel paneli `docker compose up -d --build --no-deps app` ile çalıştırın. Diğer Docker servislerine dokunmayın.
- Yeni ekranlarda ve mevcut arayüzde yapılan tüm değişikliklerde **shadcn/ui UI SDK Nova** kullanılması zorunludur. `frontend/components.json` içindeki `ui-sdk-nova` stilini koruyun.
- Arayüze dokunmadan önce depodaki [shadcn](.agents/skills/shadcn/SKILL.md) ve [ui-sdk](.agents/skills/ui-sdk/SKILL.md) becerilerini ve [arayüz geliştirme kılavuzunu](docs/ui-sdk.md) okuyun. UI SDK API'si için kurulu sürümün `frontend/node_modules/@ui-sdk/react/docs/llms.txt` indeksinden ilgili bileşen belgesine gidin.
- Önce `frontend/src/components/ui` altındaki Nova bileşenlerini yeniden kullanın. Eksik bileşenleri `npm --prefix frontend run ui -- add <bileşen>` ile ekleyin. UI SDK primitive'lerini bu ortak katmanda kapsülleyin ve ekranları bu bileşenlerle oluşturun. Başka bir bileşen kütüphanesi veya stil tabanı için kullanıcı onayı alın.
- Ortak renk ve durum token'ları `frontend/src/index.css` içindedir. Arayüz kaynakları `frontend/src` altındadır. `app/static/sdk` derleme çıktısını depoya eklemeyin.
- Dosyalar hosting sunucuları ve yetkili Drive klasörü arasında aktarılır. Panel yalnızca işlemi yönetir. Yalnızca `public_html`, `etc` ve `mail` kapsam içindedir.
- Aktarım şifrelerini yalnızca yerel şifreli bağlantı deposunda tutun. Anahtar ayrı Docker birimindedir. Şifreleri API yanıtlarına, iş kayıtlarına veya günlüklere eklemeyin. Arşiv bütünlüğü, hedef kapasitesi ve çakışma kontrollerini koruyun. Gerçek aktarım için operatör onayı alın.
- Doğrulama komutları README içindedir.
