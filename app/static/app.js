const form = document.querySelector('#transfer-form');
const api = panelApi;
const message = document.querySelector('#form-status');
const start = document.querySelector('#start');
const history = document.querySelector('#history');
let records = [], selected = null, fileOffset = 0, fileCredentials = null, busy = false, fileGeneration = 0, historyVersion = '', refreshing = false;
function credentials() {
  return Object.fromEntries(['source', 'target'].map(side => [side, Object.fromEntries(['host', 'username', 'password', 'port'].map(key => {
    const value = form.elements[side + '.' + key].value;
    return [key, key === 'port' ? Number(value) : key === 'password' ? value : value.trim()];
  }))]));
}
function clearPasswords() { for (const side of ['source', 'target']) form.elements[side + '.password'].value = ''; }
function element(tag, text, className) {
  const node = document.createElement(tag); if (text !== undefined) node.textContent = text; if (className) node.className = className; return node;
}
const numberFormat = new Intl.NumberFormat('tr-TR', {maximumFractionDigits: 1});
function errorText(value) {
  const messages = {
    INSUFFICIENT_ACCOUNT_CAPACITY: 'Kaynak veya hedef hesabın boş disk veya inode kotası yetersiz. Hesap kotalarını kontrol edin.',
    INSUFFICIENT_FILESYSTEM_CAPACITY: 'Hosting sunucusunda yeterli boş disk alanı veya inode yok.',
    ACCOUNT_CAPACITY_NOT_VERIFIED: 'Hesap kapasitesi doğrulanamadı; güvenli aktarım başlatılamadı.'
  };
  return String(value).replace(/INSUFFICIENT_ACCOUNT_CAPACITY|INSUFFICIENT_FILESYSTEM_CAPACITY|ACCOUNT_CAPACITY_NOT_VERIFIED/g, code => messages[code]);
}
function size(bytes) {
  if (bytes === undefined) return '';
  const unit = bytes < 1024 ? 0 : bytes < 1024 ** 2 ? 1 : bytes < 1024 ** 3 ? 2 : 3;
  return numberFormat.format(bytes / 1024 ** unit) + ' ' + ['B', 'KB', 'MB', 'GB'][unit];
}
const labels = {preparing: 'Hazırlanıyor', prepared: 'Hazır', starting: 'Başlıyor', running: 'Aktarılıyor', files_complete: 'Postalar doğrulanıyor', complete: 'Tamamlandı', failed: 'Başlatılamadı', blocked: 'İnceleme gerekli', stopped: 'Durduruldu', start_interrupted: 'Durum kontrolü gerekli', verification_required: 'Doğrulama gerekli'};
const phases = {hashing: 'Dosyalar kontrol ediliyor', archiving: 'Yedek hazırlanıyor', indexing_backup: 'Yedek kaydediliyor', uploading: 'Yedek gönderiliyor', uploaded: 'Yedek hazır', waiting_for_source: 'Kaynak bekleniyor', downloading: 'Hedefe aktarılıyor', staging: 'Dosyalar doğrulanıyor', staged_verified: 'Son kontroller yapılıyor', publishing: 'Dosyalar yerleştiriliyor', publishing_archive: 'Yedek tamamlanıyor', complete: 'Dosyalar doğrulandı', publication_blocked: 'Dosya çakışması var', blocked: 'İnceleme gerekli'};
function choose(record, action) {
  if (busy) return;
  fileGeneration++; selected = {record, action}; fileCredentials = null; clearPasswords();
  document.querySelector('#file-section').hidden = true;
  for (const side of ['source', 'target']) for (const key of ['host', 'username', 'port']) form.elements[side + '.' + key].value = record[side + '_' + key] || (key === 'port' ? 22 : '');
  start.textContent = action === 'files' ? 'Dosyaları göster' : 'Durumu tekrar al';
  document.querySelector('#new-transfer').hidden = false;
  message.textContent = 'Bu aktarımın şifrelerini yeniden girin. Yeni bir aktarım başlatılmayacak.';
  form.scrollIntoView({behavior: 'smooth', block: 'start'});
}
function renderHistory() {
  history.replaceChildren();
  for (const record of records) {
    const row = element('tr');
    for (const side of ['source', 'target']) {
      const cell = element('td'); cell.append(element('strong', record[side + '_username'] || 'Önceki hesap'), element('small', record[side + '_host']));
      if (side === 'source') cell.append(element('small', record.created_at ? new Date(record.created_at * 1000).toLocaleString('tr-TR') : 'Önceki aktarım'));
      row.append(cell);
    }
    const state = element('td'); state.append(element('span', labels[record.stage] || record.stage, 'badge ' + record.stage));
    const last = record.last_status;
    if (last && !['complete', 'failed', 'blocked', 'stopped', 'verification_required'].includes(record.stage)) {
      const remote = ['waiting_for_source', 'prepared', 'drive_connection'].includes(last.target?.stage) ? last.source : last.target;
      state.append(element('small', phases[remote?.stage] || 'İşlem sürüyor'));
      const done = remote?.bytes_done ?? remote?.progress?.bytes, total = remote?.total_bytes ?? remote?.progress?.totalBytes;
      if (Number(total) > 0 && done !== undefined) {
        const progress = element('progress'); progress.max = total; progress.value = Math.min(done, total); progress.setAttribute('aria-label', 'Aktarılan veri'); state.append(progress, element('small', `${size(done)} / ${size(total)}`));
      }
    }
    if (record.mail_verification?.matching) state.append(element('small', record.mail_verification.target.messages + ' posta mesajı doğrulandı'));
    if (record.mail_verification?.quota_exceeded) state.append(element('small', 'Posta kotası aşılmış', 'error'));
    if (record.last_error || record.connection_error) state.append(element('small', errorText(record.last_error || record.connection_error), 'error'));
    if (!record.monitoring && ['running', 'starting', 'start_interrupted', 'files_complete'].includes(record.stage)) state.append(element('small', 'Güncel durum için tekrar bağlanın.'));
    row.append(state);
    const backup = element('td');
    if (record.drive_folder_id && record.backup_name) {
      const link = element('a', 'Drive’da aç'); link.href = 'https://drive.google.com/drive/folders/' + encodeURIComponent(record.drive_backup_id || record.drive_folder_id); link.target = '_blank'; link.rel = 'noopener noreferrer'; backup.append(link, element('small', record.backup_name, 'backup-name'));
    } else backup.append(element('small', 'Henüz hazırlanmadı'));
    if (record.files !== undefined) backup.append(element('small', record.files.toLocaleString('tr-TR') + ' dosya · ' + size(record.bytes)));
    row.append(backup);
    const actions = element('td');
    const files = element('button', 'Dosyalar', 'secondary'); files.type = 'button'; files.addEventListener('click', () => choose(record, 'files')); actions.append(files);
    if (record.stage !== 'complete') {
      const reconnect = element('button', 'Durumu al', 'secondary'); reconnect.type = 'button'; reconnect.addEventListener('click', () => choose(record, 'reconnect')); actions.append(reconnect);
    }
    if (record.monitoring) {
      const stop = element('button', 'Durdur', 'secondary'); stop.type = 'button'; stop.addEventListener('click', async () => {
        try { await api(`/api/jobs/${record.id}/stop-active`, 'POST', {}); await refresh(); } catch (error) { message.textContent = error.message; }
      }); actions.append(stop);
    }
    row.append(actions); history.append(row);
  }
}
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  const refreshButton = document.querySelector('#refresh-history');
  refreshButton.disabled = true; refreshButton.textContent = 'Güncelleniyor…';
  try {
    records = await api('/api/jobs');
    const version = JSON.stringify(records);
    if (version !== historyVersion) { historyVersion = version; renderHistory(); }
    const count = records.length ? records.length + ' aktarım kayıtlı.' : 'Henüz aktarım yok.';
    document.querySelector('#history-status').textContent = count + ' Otomatik güncelleniyor · Son güncelleme: ' + new Date().toLocaleTimeString('tr-TR');
  } catch (error) { document.querySelector('#history-status').textContent = 'Canlı bağlantı kesildi; tekrar deneniyor. Son görülen kayıtlar gösteriliyor. ' + error.message; }
  finally { refreshing = false; refreshButton.disabled = false; refreshButton.textContent = 'Şimdi güncelle'; }
}
async function showFiles() {
  if (!fileCredentials || !selected) throw new Error('Dosya listesi için hesap bilgilerini yeniden girin.');
  const generation = ++fileGeneration, record = selected.record;
  const data = await api(`/api/jobs/${record.id}/files?offset=${fileOffset}`, 'POST', fileCredentials);
  if (generation !== fileGeneration || !fileCredentials || selected?.record.id !== record.id) return;
  document.querySelector('#file-heading').textContent = ['complete', 'files_complete', 'verification_required'].includes(record.stage) ? 'Hedefte doğrulanan dosyalar' : 'Kaynak dosya listesi';
  const list = document.querySelector('#file-list'); list.replaceChildren(); list.start = data.offset + 1;
  for (const entry of data.entries) {
    const item = element('li'); item.append(element('code', entry.path), element('small', entry.type === 'symlink' ? 'Sembolik bağ' : size(entry.size))); list.append(item);
  }
  document.querySelector('#file-status').textContent = `${data.offset + 1}–${Math.min(data.offset + data.entries.length, data.total)} / ${data.total.toLocaleString('tr-TR')} öğe · ${record.source_username || ''}@${record.source_host}`;
  document.querySelector('#previous-files').disabled = fileOffset === 0;
  document.querySelector('#next-files').disabled = fileOffset + 100 >= data.total;
  document.querySelector('#file-section').hidden = false;
}
form.addEventListener('submit', async event => {
  event.preventDefault(); if (busy) return; busy = true;
  const body = credentials(); start.disabled = true; form.querySelectorAll('fieldset').forEach(node => node.disabled = true);
  const buttonLabel = start.textContent;
  start.textContent = selected ? 'Bağlanılıyor…' : 'Başlatılıyor…';
  form.setAttribute('aria-busy', 'true');
  let requestSent = false;
  try {
    if (selected?.action === 'files') {
      fileCredentials = body; fileOffset = 0; await showFiles(); message.textContent = 'Dosya listesi açıldı.';
    } else if (selected) {
      await api(`/api/jobs/${selected.record.id}/reconnect`, 'POST', body); message.textContent = 'Sunucudaki durum alındı.';
    } else {
      message.textContent = 'Başlatma isteği gönderiliyor. Kontroller bitmeden aktarım başlamış sayılmaz; durum listede otomatik güncellenecek.';
      await api('/api/hosts', 'PUT', {source: body.source.host, target: body.target.host});
      requestSent = true;
      const job = await api('/api/transfers', 'POST', body);
      message.textContent = 'Aktarım başladı · ' + job.id + '. Listeden canlı takip edebilir, sıradaki hesabı girebilirsiniz.';
    }
    await refresh();
  } catch (error) {
    message.textContent = selected ? errorText(error.message) : (requestSent ? 'Başlatma sonucu: ' : 'Aktarım başlamadı: ') + errorText(error.message) + (requestSent ? ' Yeniden başlatmadan önce listedeki durumu kontrol edin.' : '');
    await refresh();
  }
  finally { clearPasswords(); start.disabled = false; start.textContent = buttonLabel; form.setAttribute('aria-busy', 'false'); form.querySelectorAll('fieldset').forEach(node => node.disabled = false); busy = false; }
});
document.querySelector('#new-transfer').addEventListener('click', () => { if (busy) return; fileGeneration++; selected = null; fileCredentials = null; clearPasswords(); start.textContent = 'Aktarımı başlat →'; document.querySelector('#new-transfer').hidden = true; message.textContent = ''; document.querySelector('#file-section').hidden = true; });
document.querySelector('#close-files').addEventListener('click', () => { fileGeneration++; fileCredentials = null; document.querySelector('#file-section').hidden = true; });
for (const [id, step] of [['previous-files', -100], ['next-files', 100]]) document.querySelector('#' + id).addEventListener('click', async () => { fileOffset = Math.max(0, fileOffset + step); try { await showFiles(); } catch (error) { document.querySelector('#file-status').textContent = error.message; } });
for (const side of ['source', 'target']) for (const key of ['host', 'username']) form.elements[side + '.' + key].addEventListener('input', () => { form.elements[side + '.password'].value = ''; fileCredentials = null; });
document.querySelector('#refresh-history').addEventListener('click', refresh);
api('/api/hosts').then(value => { for (const side of ['source', 'target']) if (!form.elements[side + '.host'].value) form.elements[side + '.host'].value = value[side]; }).catch(() => {});
refresh(); setInterval(refresh, 5000);
