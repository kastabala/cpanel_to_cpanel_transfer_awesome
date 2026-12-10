# cPanel Aktarım

- Yerel paneli `docker compose up -d --build --no-deps app` ile çalıştırın. Diğer Docker servislerine dokunmayın.
- Bu projedeki tüm yeni arayüz bileşenlerinde ve değiştirilen arayüzlerde varsayılan taban **shadcn/ui UI SDK**'dir. `frontend/components.json` içindeki `ui-sdk-nova` stilini kullanın. Önce `frontend/src/components/ui` içindeki bileşenleri yeniden kullanın. Yeni bileşen için `npm --prefix frontend run ui -- add <bileşen>` çalıştırın.
- Ortak arayüz renkleri `frontend/src/index.css` içinde tanımlıdır. Bileşen kaynakları `frontend/src` altında, derlenen paket `app/static/sdk` altındadır. Derleme çıktısını depoya eklemeyin.
- Dosyalar hosting sunucuları ve yetkili Drive klasörü arasında aktarılır. Panel yalnızca işlemi yönetir. Yalnızca `public_html`, `etc` ve `mail` kapsam içindedir.
- Aktarım şifrelerini yalnızca yerel şifreli bağlantı deposunda tutun. Anahtar ayrı Docker birimindedir. Şifreleri API yanıtlarına, iş kayıtlarına veya günlüklere eklemeyin. Arşiv bütünlüğü, hedef kapasitesi ve çakışma kontrollerini koruyun. Gerçek aktarım için operatör onayı alın.
- Doğrulama komutları README içindedir.
