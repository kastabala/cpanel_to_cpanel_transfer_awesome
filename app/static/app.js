const form = document.querySelector('#transfer-form');
const api = panelApi;
const message = document.querySelector('#form-status');
const start = document.querySelector('#start');
const history = document.querySelector('#history');
const deleteDialog = document.querySelector('#delete-dialog');
const confirmDelete = document.querySelector('#confirm-delete');
const cancelDelete = document.querySelector('#cancel-delete');
const deleteError = document.querySelector('#delete-error');
const deleteConnection = document.querySelector('#delete-connection');
const deletePasswords = Object.fromEntries(['source', 'target'].map(side => [side, document.querySelector('#delete-' + side + '-password')]));
let deleteRecord = null;
let records = [], retryRecord = null, fileRecord = null, fileOffset = 0, busy = false, fileGeneration = 0, historyVersion = '', refreshing = false;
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
function historyCell(label, className) {
  const cell = element('td', undefined, className);
  cell.setAttribute('role', 'cell');
  if (label) {
    const caption = element('span', label, 'mobile-label');
    caption.setAttribute('aria-hidden', 'true');
    cell.append(caption);
  }
  return cell;
}
function confirmTransferDeletion(record) {
  deleteRecord = record;
  const account = side => [record[side + '_username'], record[side + '_host']].filter(Boolean).join('@');
  const backup = record.drive_folder_id || record.drive_backup_id
    ? ' Varsa ilgili Drive yedeği Çöp Kutusu’na taşınacak.' : '';
  document.querySelector('#delete-description').textContent =
    account('source') + ' → ' + account('target') + ' aktarım kaydı silinecek.' + backup;
  deleteError.hidden = true;
  deleteConnection.hidden = !record.delete_needs_connection;
  deleteDialog.showModal();
}
cancelDelete.addEventListener('click', () => deleteDialog.close());
deleteDialog.addEventListener('cancel', event => {
  if (confirmDelete.disabled) event.preventDefault();
});
deleteDialog.addEventListener('close', () => {
  for (const field of Object.values(deletePasswords)) field.value = '';
});
confirmDelete.addEventListener('click', async () => {
  if (!deleteRecord || confirmDelete.disabled) return;
  const record = deleteRecord;
  const body = {confirmed: true};
  if (!deleteConnection.hidden) {
    for (const field of Object.values(deletePasswords)) {
      if (!field.value) { field.focus(); return; }
    }
    body.connections = Object.fromEntries(['source', 'target'].map(side => [side, {
      host: record[side + '_host'], username: record[side + '_username'],
      port: record[side + '_port'] || 22, password: deletePasswords[side].value
    }]));
    for (const field of Object.values(deletePasswords)) field.value = '';
  }
  cancelDelete.disabled = confirmDelete.disabled = true;
  confirmDelete.textContent = 'Siliniyor…';
  deleteError.hidden = true;
  try {
    await api('/api/jobs/' + record.id, 'DELETE', body);
    if (fileRecord?.id === record.id) document.querySelector('#close-files').click();
    if (retryRecord?.id === record.id) document.querySelector('#new-transfer').click();
    deleteDialog.close();
    const feedback = document.querySelector('#history-feedback');
    feedback.hidden = false;
    feedback.textContent = 'Aktarım kaydı silindi.';
    await refresh();
    document.querySelector('#refresh-history').focus();
  } catch (error) {
    deleteError.textContent = error.message;
    deleteError.hidden = false;
  } finally {
    cancelDelete.disabled = confirmDelete.disabled = false;
    confirmDelete.textContent = 'Sil';
  }
});
const numberFormat = new Intl.NumberFormat('tr-TR', {maximumFractionDigits: 1});
function errorText(value) {
  const messages = {
    INSUFFICIENT_ACCOUNT_CAPACITY: 'Kaynak veya hedef hesabın boş disk veya inode kotası yetersiz. Hesap kotalarını kontrol edin.',
    INSUFFICIENT_FILESYSTEM_CAPACITY: 'Hosting sunucusunda yeterli boş disk alanı veya inode yok.',
    ACCOUNT_CAPACITY_NOT_VERIFIED: 'Hesap kapasitesi doğrulanamadı; güvenli aktarım başlatılamadı.',
    SOURCE_CHANGED_DURING_ARCHIVE: 'Yedek hazırlanırken kaynak dosyalar değişti. Tekrar dene ile yeni bir yedek oluşturabilirsin.',
    SOURCE_FILES_KEEP_CHANGING: 'Kaynak dosyalar değişmeye devam ediyor. Yoğun dosya yazımı durduktan sonra tekrar dene.',
    TARGET_ALREADY_HAS_MAILBOXES: 'Hedefte posta hesabı var. Posta biçimi değiştirilemedi.',
    TARGET_MAIL_DATA_ALREADY_EXISTS: 'Hedefte posta verisi var. Posta biçimi değiştirilemedi.',
    TARGET_MAILBOX_QUOTA_LIMIT: 'Kaynak posta kutusunun kotası hedef cPanel sınırını aşıyor.',
    TARGET_MAILBOX_QUOTA_NOT_VERIFIED: 'Hedef posta kutusu kotası doğrulanamadı.',
    TARGET_MAILBOX_DATA_EXCEEDS_QUOTA: 'Kaynak posta verisi hedef posta kutusunun kotasına sığmıyor.',
    SOURCE_MAILBOX_USAGE_NOT_VERIFIED: 'Kaynak posta kutusunun doluluğu doğrulanamadı.',
    CPANEL_ADD_POP_FAILED: 'Hedef cPanel posta hesabını oluşturamadı.'
  };
  return String(value).replace(new RegExp(Object.keys(messages).join('|'), 'g'), code => messages[code]);
}
function size(bytes) {
  if (bytes === undefined) return '';
  const unit = bytes < 1024 ? 0 : bytes < 1024 ** 2 ? 1 : bytes < 1024 ** 3 ? 2 : 3;
  return numberFormat.format(bytes / 1024 ** unit) + ' ' + ['B', 'KB', 'MB', 'GB'][unit];
}
const labels = {preparing: 'Hazırlanıyor', prepared: 'Hazır', starting: 'Başlıyor', running: 'Aktarılıyor', files_complete: 'Postalar doğrulanıyor', complete: 'Tamamlandı', failed: 'Başlatılamadı', blocked: 'İnceleme gerekli', stopped: 'Durduruldu', start_interrupted: 'Durum kontrolü gerekli', verification_required: 'Doğrulama gerekli'};
const phases = {hashing: 'Kaynak dosyaları taranıyor', archiving: 'Şifreli yedek hazırlanıyor', measuring_archive: 'Sıkıştırılmış yedek boyutu ölçülüyor', archive_ready: 'Yedek hazır, yükleme bekleniyor', indexing_backup: 'Drive klasörü hazırlanıyor', uploading: 'Drive’a yükleniyor', uploaded: 'Drive yedeği hazır', waiting_for_source: 'Hedef, kaynak yedeğini bekliyor', downloading: 'Drive’dan hedefe indiriliyor', staging: 'Arşiv açılıyor ve doğrulanıyor', staged_verified: 'Hedef ön kontrolleri yapılıyor', publishing: 'Dosyalar hedefe yerleştiriliyor', publishing_archive: 'Drive yedeği sonlandırılıyor', verifying_publication: 'Hedef dosyalarının bütünlüğü doğrulanıyor', complete: 'Dosyalar doğrulandı'};
const inFlight = ['preparing', 'starting', 'running', 'start_interrupted', 'files_complete'];
function needsMonitor(record) {
  return ['running', 'files_complete'].includes(record.stage) && !record.monitoring;
}
function transferProgress(record) {
  const last = record.last_status;
  const waiting = last && ['waiting_for_source', 'prepared', 'drive_connection'].includes(last.target?.stage);
  const remote = waiting && last.source?.stage !== 'uploaded' ? last.source : last?.target;
  const stopped = remote?.worker_running === false && !['complete', 'uploaded', 'prepared', 'drive_connection'].includes(remote.stage);
  const checkedAt = remote?.checked_at || record.last_checked_at;
  const stale = checkedAt && Date.now() / 1000 - checkedAt > 45;
  const paused = record.stage !== 'preparing' && (!record.monitoring || (!remote?.checked_at && record.connection_error) || stopped || stale);
  return {remote, stopped, paused, checkedAt};
}
function renderTransferProgress(cell, record, {remote, stopped, paused, checkedAt}) {
  if (remote?.stage && record.stage !== 'files_complete') {
    const phase = remote.stage === 'retrying_archive'
      ? 'Kaynak değişti, yedek yeniden hazırlanıyor (' + remote.attempt + '/' + remote.attempts + ')'
      : phases[remote.stage] || 'Sunucu durumu bekleniyor';
    cell.append(element('small', phase, 'transfer-phase'));
  } else if (record.stage === 'preparing') {
    cell.append(element('small', 'SSH, Drive ve boş alan kontrol ediliyor.', 'transfer-phase'));
  } else if (record.stage === 'starting' || (record.stage === 'running' && !remote)) {
    cell.append(element('small', 'Sunucudan ilk durum bekleniyor.', 'transfer-phase'));
  }
  const entries = Number.isFinite(remote?.entries_done) && Number(remote?.total_entries) > 0;
  const done = entries ? remote.entries_done : remote?.bytes_done ?? remote?.progress?.bytes;
  const total = entries ? remote.total_entries : remote?.total_bytes ?? remote?.progress?.totalBytes;
  if (Number.isFinite(done) && Number(total) > 0 && record.stage !== 'files_complete') {
    const progress = element('progress');
    progress.max = total;
    progress.value = Math.min(done, total);
    progress.setAttribute('aria-label', phases[remote.stage] || 'Aşama ilerlemesi');
    const count = entries ? numberFormat.format(done) + ' / ' + numberFormat.format(total) + ' öğe' : size(done) + ' / ' + size(total);
    const indicator = element('transfer-progress');
    indicator.append(progress);
    cell.append(indicator, element('small', count + ' · %' + Math.floor(progress.value * 100 / total)));
  } else if (Number.isFinite(remote?.files_done) && record.stage !== 'files_complete') {
    cell.append(element('small', numberFormat.format(remote.files_done) + ' dosya işlendi'));
  }
  if (paused) cell.append(element('small', stopped ? 'Uzak işlem çalışmıyor.' : 'Canlı ilerleme doğrulanamıyor. Son kayıt gösteriliyor.', 'error'));
  if (checkedAt) {
    const time = new Date(checkedAt * 1000).toLocaleTimeString('tr-TR');
    cell.append(element('small', 'Son sunucu yanıtı ' + time));
  }
}
function mailFormatConflict(record) {
  const target = record.last_status?.target;
  return record.stage === 'blocked' && target?.stage === 'publication_blocked'
    && target.conflict_count === 1 && target.conflicts?.[0] === 'mail/mailbox_format.cpanel';
}
function canResumePublication(record) {
  const target = record.last_status?.target;
  return mailFormatConflict(record) || (record.stage === 'blocked'
    && (target?.stage === 'publication_blocked'
      || ['NEW_TARGET_FILE_REQUIRES_REVIEW', 'TARGET_MAIL_DATA_ALREADY_EXISTS', 'ARCHIVE_NOT_STAGED_AND_VERIFIED',
        'CPANEL_ADD_POP_FAILED', 'TARGET_MAILBOX_QUOTA_LIMIT'].includes(target?.error)));
}
async function retryFromHistory(record, button) {
  if (!record.resume_ready) {
    prepareRetry(record);
    return;
  }
  const reconnect = needsMonitor(record);
  const resume = canResumePublication(record);
  if (resume && !window.confirm('Panel hedefi yeniden kontrol edecek ve uygun dosyaları hazır yedekten yerleştirecek. Devam edilsin mi?')) return;
  button.disabled = true;
  try {
    const action = reconnect ? 'reconnect' : resume ? 'resume-publication' : 'retry';
    await api(`/api/jobs/${record.id}/${action}`, 'POST');
    const feedback = document.querySelector('#history-feedback');
    feedback.hidden = false;
    feedback.textContent = reconnect ? 'Mevcut aktarım izleniyor.'
      : resume ? 'Hazır yedekten hedefe yerleştirme sürüyor.' : 'Mevcut aktarım yeniden başlatıldı.';
  } catch (error) {
    const feedback = document.querySelector('#history-feedback');
    feedback.hidden = false;
    feedback.textContent = errorText(error.message);
  } finally {
    button.disabled = false;
    await refresh();
  }
}
function prepareRetry(record) {
  if (busy) return;
  retryRecord = record;
  clearPasswords();
  for (const side of ['source', 'target']) for (const key of ['host', 'username', 'port'])
    form.elements[side + '.' + key].value = record[side + '_' + key] || (key === 'port' ? 22 : '');
  const interrupted = record.stage === 'start_interrupted';
  const resume = canResumePublication(record);
  start.textContent = needsMonitor(record) ? 'İzlemeyi bağla' : resume ? 'Doğrula ve devam et' : interrupted ? 'Başlatmayı tamamla' : 'Aktarımı yeniden başlat';
  document.querySelector('#new-transfer').hidden = false;
  message.textContent = needsMonitor(record)
    ? 'Sunucudaki mevcut aktarımı izlemek için bağlantıyı bir kez doğrulayın.'
    : resume
    ? 'Şifreleri girip onayla. Hedef tekrar kontrol edilir ve hazır yedekten devam edilir.'
    : interrupted
    ? 'Mevcut aktarımı güvenli şekilde devam ettirmek için şifreleri girin.'
    : 'Aynı aktarımın bağlantı şifrelerini girin veya güncelleyin.';
  form.scrollIntoView({behavior: 'smooth', block: 'start'});
}
function renderHistory() {
  history.replaceChildren();
  for (const record of records) {
    const row = element('tr');
    row.setAttribute('role', 'row');
    for (const side of ['source', 'target']) {
      const cell = historyCell(side === 'source' ? 'Kaynak' : 'Hedef'); cell.append(element('strong', record[side + '_username'] || 'Önceki hesap'), element('small', record[side + '_host']));
      if (side === 'source') cell.append(element('small', record.created_at ? new Date(record.created_at * 1000).toLocaleString('tr-TR') : 'Önceki aktarım'));
      row.append(cell);
    }
    const resume = canResumePublication(record);
    const state = historyCell('Durum');
    const progress = inFlight.includes(record.stage) ? transferProgress(record) : null;
    const label = record.stage === 'running' && progress.paused
      ? (progress.stopped ? 'İşlem durdu' : 'Durum belirsiz')
      : labels[record.stage] || record.stage;
    state.append(element('span', resume ? 'Yedek hazır' : label, 'badge ' + record.stage));
    const last = record.last_status;
    if (progress) renderTransferProgress(state, record, progress);
    if (record.mail_verification?.matching) state.append(element('small', record.mail_verification.target.messages + ' posta mesajı doğrulandı'));
    if (record.target_cleanup?.cleaned === false) {
      state.append(element('small', 'Hedefteki geçici kopyalar henüz temizlenmedi.'));
    }
    for (const [address, quota] of Object.entries(last?.target?.mail_quota_adjustments || {})) {
      state.append(element('small', address + ' · Hedef posta kotası ' + size(quota.target_quota_mib * 1024 ** 2)));
    }
    if (record.stage === 'verification_required' && last?.target?.stage === 'complete') {
      const proof = record.mail_verification;
      state.append(element('small', numberFormat.format(last.target.files_verified) + ' dosya doğrulandı.'));
      if (proof?.source && proof?.target) state.append(element('small',
        'Posta mesajları: kaynak ' + numberFormat.format(proof.source.messages) + ', hedef ' + numberFormat.format(proof.target.messages) + '.',
        'error'));
    }
    for (const path of last?.target?.preserved_target_paths || []) {
      state.append(element('small', 'Hedefte korundu: ' + path + ' · Kaynak kopyası yedekte.'));
    }
    if (record.mail_verification?.quota_exceeded) state.append(element('small', 'Posta kotası aşılmış', 'error'));
    if (resume && (mailFormatConflict(record) || last?.target?.stage === 'blocked')) state.append(element('small', mailFormatConflict(record)
      ? 'Hedefin posta biçimi farklı. Yedekten devam edebilirsin.'
      : 'Hedefte yeni dosya oluştu. Yedekten devam ederken yeniden kontrol edilecek.'));
    else if (last?.target?.stage === 'publication_blocked' && last.target.conflicts?.length) {
      state.append(element('small', last.target.conflict_count + ' hedef dosyası farklı. İlk çakışma: ' + last.target.conflicts[0], 'error'));
    } else if (record.last_error || record.connection_error) state.append(element('small', errorText(record.last_error || record.connection_error), 'error'));
    row.append(state);
    const backup = historyCell('Yedek');
    if (record.drive_backup_id) {
      const link = element('a', 'Drive’da aç'); link.href = 'https://drive.google.com/drive/folders/' + encodeURIComponent(record.drive_backup_id); link.target = '_blank'; link.rel = 'noopener noreferrer'; link.title = record.backup_name || ''; backup.append(link);
    } else backup.append(element('small', 'Henüz hazırlanmadı'));
    if (record.files !== undefined) backup.append(element('small', record.files.toLocaleString('tr-TR') + ' dosya · ' + size(record.bytes)));
    row.append(backup);
    const actionCell = historyCell(null, 'history-actions');
    const actions = element('div', undefined, 'row-actions');
    if (record.stage !== 'failed') {
      const files = element('button', 'Dosyalar', 'secondary');
      files.type = 'button';
      files.addEventListener('click', () => { fileRecord = record; fileOffset = 0; return showFiles(); });
      actions.append(files);
    }
    const status = element('button', 'Durumu al', 'secondary');
    status.type = 'button';
    status.addEventListener('click', refresh);
    actions.append(status);
    const reconnectNeeded = needsMonitor(record);
    const retryAvailable = ['failed', 'blocked', 'stopped', 'start_interrupted'].includes(record.stage) && !record.monitoring;
    if (reconnectNeeded) {
      const reconnect = element('button', 'İzlemeyi bağla', 'secondary');
      reconnect.type = 'button';
      reconnect.addEventListener('click', () => retryFromHistory(record, reconnect));
      actions.append(reconnect);
    }
    if (retryAvailable) {
      const retry = element('button', resume ? 'Yedekten devam et' : record.stage === 'start_interrupted' ? 'Başlatmayı tamamla' : 'Tekrar dene', 'secondary');
      retry.type = 'button';
      retry.addEventListener('click', () => retryFromHistory(record, retry));
      actions.append(retry);
    }
    if (record.resume_ready && (reconnectNeeded || retryAvailable)) {
      const update = element('button', 'Şifreleri güncelle', 'secondary');
      update.type = 'button';
      update.addEventListener('click', () => prepareRetry(record));
      actions.append(update);
    }
    if (record.monitoring) {
      const stop = element('button', 'Durdur', 'secondary'); stop.type = 'button'; stop.addEventListener('click', async () => {
        try { await api(`/api/jobs/${record.id}/stop-active`, 'POST', {}); await refresh(); } catch (error) { message.textContent = error.message; }
      }); actions.append(stop);
    }
    if (record.stage === 'complete' && record.target_cleanup?.cleaned === false && !record.monitoring) {
      const cleanup = element('button', 'Geçici kopyaları temizle', 'secondary');
      cleanup.type = 'button';
      cleanup.addEventListener('click', async () => {
        cleanup.disabled = true;
        try {
          const result = await api('/api/jobs/' + record.id + '/cleanup', 'POST');
          if (!result.cleaned) message.textContent = 'Geçici kopyalar korunuyor. Drive yedeğini ve hedef bağlantısını kontrol edin.';
        } catch (error) { message.textContent = error.message; }
        finally { cleanup.disabled = false; await refresh(); }
      });
      actions.append(cleanup);
    }
    if (['failed', 'complete', 'blocked', 'stopped', 'verification_required'].includes(record.stage) && !record.monitoring) {
      const remove = element('button', 'Sil', 'danger-outline');
      remove.type = 'button';
      remove.addEventListener('click', () => confirmTransferDeletion(record));
      actions.append(remove);
    }
    actionCell.append(actions);
    row.append(actionCell); history.append(row);
  }
}
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  const refreshButton = document.querySelector('#refresh-history');
  refreshButton.disabled = true; refreshButton.textContent = 'Güncelleniyor…';
  try {
    records = await api('/api/jobs');
    const version = JSON.stringify([records, records.filter(record => inFlight.includes(record.stage)).map(record => transferProgress(record).paused)]);
    if (version !== historyVersion) { historyVersion = version; renderHistory(); }
    const count = records.length ? records.length + ' aktarım kayıtlı.' : 'Henüz aktarım yok.';
    document.querySelector('#history-status').textContent = count + ' Otomatik güncelleniyor · Son güncelleme: ' + new Date().toLocaleTimeString('tr-TR');
  } catch (error) { document.querySelector('#history-status').textContent = 'Canlı bağlantı kesildi; tekrar deneniyor. Son görülen kayıtlar gösteriliyor. ' + error.message; }
  finally { refreshing = false; refreshButton.disabled = false; refreshButton.textContent = 'Şimdi güncelle'; }
}
async function showFiles() {
  if (!fileRecord) return;
  const generation = ++fileGeneration, record = fileRecord;
  const section = document.querySelector('#file-section');
  const status = document.querySelector('#file-status');
  const list = document.querySelector('#file-list');
  section.hidden = false;
  list.replaceChildren();
  document.querySelector('#file-heading').textContent = 'Dosya listesi';
  status.textContent = 'Dosya listesi okunuyor…';
  for (const id of ['previous-files', 'next-files']) document.querySelector('#' + id).disabled = true;
  let data;
  try {
    data = await api(`/api/jobs/${record.id}/files?offset=${fileOffset}`);
  } catch (error) {
    if (generation === fileGeneration) status.textContent = error.message;
    return;
  }
  if (generation !== fileGeneration) return;
  document.querySelector('#file-heading').textContent = ['complete', 'files_complete', 'verification_required'].includes(record.stage) ? 'Hedefte doğrulanan dosyalar' : 'Kaynak dosya listesi';
  list.start = data.offset + 1;
  for (const entry of data.entries) {
    const item = element('li'); item.append(element('code', entry.path), element('small', entry.type === 'symlink' ? 'Sembolik bağ' : size(entry.size))); list.append(item);
  }
  document.querySelector('#file-status').textContent = `${data.entries.length ? data.offset + 1 : 0}–${Math.min(data.offset + data.entries.length, data.total)} / ${data.total.toLocaleString('tr-TR')} öğe · ${record.source_username || ''}@${record.source_host}`;
  document.querySelector('#previous-files').disabled = fileOffset === 0;
  document.querySelector('#next-files').disabled = fileOffset + 100 >= data.total;
  document.querySelector('#file-section').hidden = false;
}
form.addEventListener('submit', async event => {
  event.preventDefault(); if (busy) return; busy = true;
  const body = credentials(); start.disabled = true; form.querySelectorAll('fieldset').forEach(node => node.disabled = true);
  let buttonLabel = start.textContent;
  start.textContent = 'Başlatılıyor…';
  form.setAttribute('aria-busy', 'true');
  let requestSent = false;
  try {
    if (retryRecord && canResumePublication(retryRecord)) {
      await api(`/api/jobs/${retryRecord.id}/resume-publication`, 'POST', body);
      message.textContent = 'Hazır yedekten hedefe yerleştirme sürüyor.';
    } else if (retryRecord && needsMonitor(retryRecord)) {
      await api(`/api/jobs/${retryRecord.id}/reconnect`, 'POST', body);
      message.textContent = 'Mevcut aktarım izleniyor.';
    } else if (retryRecord) {
      await api(`/api/jobs/${retryRecord.id}/retry`, 'POST', body);
      message.textContent = 'Mevcut aktarım yeniden başlatıldı.';
    } else {
      message.textContent = 'Başlatma isteği gönderiliyor. Kontroller bitmeden aktarım başlamış sayılmaz; durum listede otomatik güncellenecek.';
      await api('/api/hosts', 'PUT', {source: body.source.host, target: body.target.host});
      requestSent = true;
      const job = await api('/api/transfers', 'POST', body);
      message.textContent = 'Aktarım başladı · ' + job.id + '. Listeden canlı takip edebilir, sıradaki hesabı girebilirsiniz.';
    }
    retryRecord = null;
    buttonLabel = 'Aktarımı başlat →';
    document.querySelector('#new-transfer').hidden = true;
    await refresh();
  } catch (error) {
    message.textContent = retryRecord?.stage === 'start_interrupted' ? errorText(error.message) : (requestSent ? 'Başlatma sonucu: ' : 'Aktarım başlamadı: ') + errorText(error.message) + (requestSent ? ' Yeniden başlatmadan önce listedeki durumu kontrol edin.' : '');
    await refresh();
  }
  finally { clearPasswords(); start.disabled = false; start.textContent = buttonLabel; form.setAttribute('aria-busy', 'false'); form.querySelectorAll('fieldset').forEach(node => node.disabled = false); busy = false; }
});
document.querySelector('#new-transfer').addEventListener('click', () => {
  if (busy) return;
  retryRecord = null;
  clearPasswords();
  start.textContent = 'Aktarımı başlat →';
  document.querySelector('#new-transfer').hidden = true;
  message.textContent = '';
});
document.querySelector('#close-files').addEventListener('click', () => {
  fileGeneration++;
  fileRecord = null;
  document.querySelector('#file-section').hidden = true;
});
for (const [id, step] of [['previous-files', -100], ['next-files', 100]]) {
  document.querySelector('#' + id).addEventListener('click', () => {
    fileOffset = Math.max(0, fileOffset + step);
    return showFiles();
  });
}
for (const side of ['source', 'target']) for (const key of ['host', 'username'])
  form.elements[side + '.' + key].addEventListener('input', () => { form.elements[side + '.password'].value = ''; });
document.querySelector('#refresh-history').addEventListener('click', refresh);
api('/api/hosts').then(value => { for (const side of ['source', 'target']) if (!form.elements[side + '.host'].value) form.elements[side + '.host'].value = value[side]; }).catch(() => {});
refresh(); setInterval(refresh, 5000);
