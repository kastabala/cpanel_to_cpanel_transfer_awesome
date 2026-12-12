---
title: "Drive yedeklerinde GPG anahtarını ilk hedeften bağımsız saklama"
date: 2026-12-12
status: proposed
tags: [gpg, drive, yedekleme, kurtarma]
---

# Drive yedeklerinde GPG anahtarını ilk hedeften bağımsız saklama

**Karar alındı, uygulama bekliyor.** Bundan sonra her yeni yedeğin özel anahtarı, yedek saklandığı sürece hem operatörün kontrolünde hem de ilgili Drive yedek klasöründe şifreli olarak korunmalı. Bu kural doğrudan aktarımlarda oluşan yedekleri ve bağımsız kaynak yedeklerini kapsar.

## Neden gerekli?

Bir geri yükleme denemesinde SSH girişi başarılı oldu, ancak ilk hedefteki özgün aktarım dizini bulunamadı (`JOB_DIRECTORY_NOT_FOUND`). Mevcut akış, arşivi açmak için bu dizindeki `gnupg/` ve `key-ready.json` dosyasına ihtiyaç duyuyor. cPanel şifresi hesaba erişim sağlar. Şifreli Drive arşivini açmak için ayrıca özgün GPG özel anahtarı gerekir.

## Yeni yedekler için kabul koşulları

1. Her yedek için ayrı bir GPG anahtarı kullan. Arşiv oluşturulmadan önce özel anahtarı operatörün yönettiği şifreli depoya kaydet ve geri okunabildiğini doğrula.
2. Aynı özel anahtarın ikinci kopyasını, operatörün bağımsız kurtarma anahtarıyla şifreleyerek yetkili Drive yedek klasörüne koy. Bu kopyayı açan kurtarma anahtarını Drive ve panel cihazından bağımsız, operatörün kontrolündeki güvenli bir yerde sakla. Drive'a açık özel anahtar, cPanel şifresi veya yerel bağlantı deposunun anahtarını yükleme.
3. Her iki kopyayı yedek kimliği, GPG parmak izi ve arşivin SHA-256 özetiyle eşleştir. Drive kopyasını geri okuyup doğrula. Kopyalardan biri eksik, bozuk veya başka bir yedeğe aitse yedeği **Hazır** sayma. Sorunu operatöre bildir ve doğrulanmış kopyaları koru.
4. Hedef hesabın silinmesi, geçici dosya temizliği veya bir denemenin silinmesi kurtarma kopyalarını etkilememeli. Özel anahtarlar ve kurtarma sırları API yanıtlarına, iş kayıtlarına veya günlüklere girmemeli.
5. İki ayrı kurtarma testi yap. İlk hedef yokken yerel kopyayla, ardından ilk hedef ve yerel depo yokken Drive kopyası ve bağımsız kurtarma anahtarıyla aynı test arşivini aç. Her iki durumda da arşiv bütünlüğünü doğrula. Gerçek aktarımda kapasite, çakışma ve operatör onayı kontrollerini koru.

## Mevcut yedekler

İki kopyası doğrulanmamış eski yedekleri ilk hedefe bağımlı kabul et. Hedefi kapatmadan önce özgün aktarım dizinini koru. Dizin kayıpsa ilk hedefin sunucu yedeğinden `~/.cpanel-migration/<ilk-aktarım-kimliği>/` dizinini geri yükle ve anahtarın eşleştiğini doğrula. Özgün anahtarın hiçbir kopyası bulunamazsa yeni bir anahtar eski arşivi açamaz. Kaynak hâlâ erişilebiliyorsa güncel veriden yeni yedek alınabilir.
