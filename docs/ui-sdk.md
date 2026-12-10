# UI SDK geliştirme kılavuzu

cPanel Aktarım panelinin tüm arayüz çalışmaları shadcn/ui **UI SDK Nova** ile yapılır. `frontend/components.json` dosyasındaki `ui-sdk-nova` stili, shadcn CLI'nin UI SDK tabanından bileşen seçmesini sağlar. Aktarımlar ve Teknik ayarlar ortak React/Vite girişini kullanır. [shadcn yapılandırması](https://ui.shadcn.com/docs/components-json) · [UI SDK React](https://ui-sdk.dev/docs/react)

## Bileşen ekleme

1. Depo kapsamındaki `shadcn` ve `ui-sdk` becerilerine başvurun. Kurulu UI SDK sürümünün belge indeksi `frontend/node_modules/@ui-sdk/react/docs/llms.txt` içindedir. Yeni bir primitive gerektiğinde aynı dizindeki `core.md` ve `rendering.md` belgelerinin ilgili bölümlerini inceleyin. [UI SDK kurulumu](https://ui-sdk.dev/docs/react/installation)
2. `frontend/src/components/ui` altındaki bileşenleri önce yeniden kullanın. Yeni bir bileşen için depo kökünden aşağıdaki komutları çalıştırın. `<bileşen>` yerine kayıt adı yazın. Önizlemede kaynak ve bağımlılık değişikliklerini kontrol edin. [shadcn CLI](https://ui.shadcn.com/docs/cli#add)

   ```sh
   npm --prefix frontend run ui -- info --json
   npm --prefix frontend run ui -- docs <bileşen>
   npm --prefix frontend run ui -- add <bileşen> --dry-run
   npm --prefix frontend run ui -- add <bileşen>
   ```

3. Ekranlarda ortak Nova bileşenlerini birleştirin. Bir UI SDK primitive'i gerekiyorsa ortak katmanda kapsülleyin. Mevcut bileşeni güncellerken `add --diff` ile yerel değişiklikleri inceleyin. `@ui-sdk/react` ve `@ui-sdk/core` paketlerini eş sürümlerde güncelleyin ve npm kilit dosyasını birlikte kaydedin. [UI SDK bileşen kurulumu](https://ui-sdk.dev/docs/react/installation)

## Tema ve etkileşim

- Renk, odak ve durum token'larını `frontend/src/index.css` üzerinden tanımlayın. Bileşenlerde `bg-primary`, `text-muted-foreground` ve `border-border` gibi semantik sınıfları kullanın. İşlevsel ikonlar Lucide'dan gelir. [shadcn tema token'ları](https://ui.shadcn.com/docs/theming)
- Etiketleri, klavye gezinmesini, pencere kapanınca odağın dönüşünü ve `prefers-reduced-motion` davranışını koruyun. FastAPI'nin HTML yanıtına verdiği stil nonce'u, UI SDK'nin çalışma anında eklediği stiller içindir. Yeni arayüzler bu mekanizmayı kullanır.
- Emil Kowalski becerileri hareket ve arayüz ayrıntıları için kullanılabilir. Resmî becerilerle birlikte `.agents/skills` altında proje kapsamında tutulurlar. Sürümleri `skills-lock.json` kaydeder. Panel çalışmalarında tasarım referansı olarak mevcut Nova bileşenlerini ve çalışan arayüzü kullanın.

## Doğrulama

Arayüz değiştiğinde [README'deki ön yüz kontrollerini](../README.md#geliştirme-ve-doğrulama) çalıştırın. Değişen ekranı masaüstü ve mobil genişlikte, klavyeyle ve varsa hata veya boş durumlarıyla kontrol edin. Derlenen `app/static/sdk` çıktısı Git dışında kalır.
