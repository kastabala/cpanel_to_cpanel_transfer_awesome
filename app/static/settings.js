const form = document.querySelector('#connections');
const token = document.querySelector('meta[name=csrf-token]').content;
const saved = document.querySelector('#saved');
const status = document.querySelector('#status');
const results = document.querySelector('#results');
let saving = false;

const driveStatus = document.querySelector('#drive-status');
const driveFolder = document.querySelector('#drive-folder');
async function refreshDrive() {
  try {
    const value = await api('/api/drive/status');
    driveStatus.textContent = value.connected ? 'Google Drive bağlı · Yalnızca uygulamanın dosyaları' + (value.folder ? ' · ' + value.folder.name : '') : 'Google Drive henüz bağlı değil.';
    driveFolder.hidden = !value.connected || Boolean(value.folder);
  } catch (error) { driveStatus.textContent = error.message; }
}
document.querySelector('#drive-client').addEventListener('submit', async event => {
  event.preventDefault();
  const fields = event.target.elements;
  try {
    const value = await api('/api/drive/client', 'POST', {client_id: fields.client_id.value, client_secret: fields.client_secret.value});
    const link = document.querySelector('#drive-auth');
    link.href = value.url; link.hidden = false;
    driveStatus.textContent = 'Google ile bağlan bağlantısından sınırlı erişimi tamamlayın.';
  } catch (error) { driveStatus.textContent = error.message; }
  finally { fields.client_secret.value = ''; }
});
driveFolder.addEventListener('click', async () => {
  driveFolder.disabled = true;
  try { await api('/api/drive/folder', 'POST', {}); await refreshDrive(); }
  catch (error) { driveStatus.textContent = error.message; }
  finally { driveFolder.disabled = false; }
});
refreshDrive();

function endpoints() {
  return Object.fromEntries(['source', 'target'].map(side => [side,
    Object.fromEntries(['host', 'username', 'password', 'port'].map(key => {
      const value = form.elements[`${side}.${key}`].value;
      return [key, key === 'port' ? Number(value) : value];
    }))]));
}
const jobStatus = document.querySelector('#job-status');
const jobId = document.querySelector('#job-id');
const jobProgress = document.querySelector('#job-progress');
let polling;
api('/api/jobs').then(jobs => {
  if (!jobId.value && jobs.length) {
    jobId.value = jobs[0].id;
    if (jobs[0].mail_verification?.matching) {
      jobProgress.textContent = JSON.stringify(jobs[0].mail_verification, null, 2);
      jobStatus.textContent = `Aktarım doğrulandı · ${jobs[0].mail_verification.target.messages} posta mesajı eşleşiyor. Güncel durumu hesap bilgileriyle tekrar sorgulayabilirsiniz.`;
      if (jobs[0].mail_verification.quota_exceeded) jobStatus.textContent += ' Posta kotası aşılmış; yeni mesaj alımı için kota düzeltilmeli.';
    } else jobStatus.textContent = 'Kayıtlı aktarım bulundu. Hesap bilgilerini girerek sunucudaki durumunu tekrar alabilirsiniz.';
  }
}).catch(() => {});
async function getJobStatus() {
  try {
    const value = await api(`/api/jobs/${jobId.value}/status`, 'POST', endpoints());
    jobProgress.textContent = JSON.stringify(value, null, 2);
    jobStatus.textContent = value.target.stage === 'complete' ? 'Dosya özetleri ve cPanel posta hesapları doğrulandı. Posta kutusuna giriş ve yeni mesaj teslimi ayrıca doğrulanmalı.' : value.target.stage === 'staged_verified' ? 'Arşiv hedefte doğrulandı; güvenli yayınlama hazırlanıyor.' : 'Sunucudaki güncel durum alındı.';
    if (['complete', 'publication_blocked', 'blocked'].includes(value.target.stage) || value.source.stage === 'blocked') clearInterval(polling);
  } catch (error) { jobStatus.textContent = error.message; clearInterval(polling); }
}
document.querySelector('#prepare-job').addEventListener('click', async event => {
  event.target.disabled = true;
  jobStatus.textContent = 'İki hesapta kota ve erişim doğrulanıyor; ayrı aktarım alanı hazırlanıyor…';
  try {
    const body = endpoints(); body.folders = [...form.querySelectorAll('[name=folder]:checked')].map(item => item.value);
    const value = await api('/api/jobs/prepare', 'POST', body);
    jobId.value = value.id; jobProgress.textContent = JSON.stringify(value, null, 2);
    jobStatus.textContent = 'Hazır. Şifreli arşivi göndermek için aktarımı başlatın.';
  } catch (error) { jobStatus.textContent = error.message; }
  finally { event.target.disabled = false; }
});
document.querySelector('#start-job').addEventListener('click', async event => {
  event.target.disabled = true;
  try {
    if (!jobId.value) {
      const body = endpoints(); body.folders = [...form.querySelectorAll('[name=folder]:checked')].map(item => item.value);
      jobStatus.textContent = 'Kapasite ve erişim doğrulanıyor; aktarım hazırlanıyor…';
      const prepared = await api('/api/jobs/prepare', 'POST', body);
      jobId.value = prepared.id;
    }
    await api(`/api/jobs/${jobId.value}/start`, 'POST', endpoints());
    jobStatus.textContent = 'Sunucudaki bağımsız aktarım başladı. Bu panel kapanırsa aktarım devam eder; kimlik ve hesap bilgileriyle durumu tekrar alabilirsiniz.';
    clearInterval(polling); polling = setInterval(getJobStatus, 5000);
    await getJobStatus();
  } catch (error) { jobStatus.textContent = error.message; }
  finally { event.target.disabled = false; }
});
document.querySelector('#job-status-button').addEventListener('click', getJobStatus);
document.querySelector('#restore-drive').addEventListener('click', async () => {
  try { await api(`/api/jobs/${jobId.value}/restore-drive`, 'POST', endpoints()); await refreshDrive(); }
  catch (error) { driveStatus.textContent = error.message; }
  finally { for (const side of ['source', 'target']) form.elements[side + '.password'].value = ''; }
});
document.querySelector('#stop-job').addEventListener('click', async () => {
  try { await api(`/api/jobs/${jobId.value}/stop`, 'POST', endpoints()); clearInterval(polling); jobStatus.textContent = 'Durdurma isteği iki sunucuya iletildi. Durumu tekrar alarak doğrulayın.'; }
  catch (error) { jobStatus.textContent = error.message; }
});
document.querySelector('#publication-plan').addEventListener('click', async () => {
  try { const value = await api(`/api/jobs/${jobId.value}/publication-plan`, 'POST', endpoints()); jobProgress.textContent = JSON.stringify(value, null, 2); jobStatus.textContent = value.conflict_count ? 'Çakışmalar var; mevcut dosyalara yazılmadı.' : 'Mevcut dosyalarla çakışma yok.'; }
  catch (error) { jobStatus.textContent = error.message; }
});
document.querySelector('#publish-job').addEventListener('click', async event => {
  event.target.disabled = true;
  try { await api(`/api/jobs/${jobId.value}/publish`, 'POST', endpoints()); jobStatus.textContent = 'Hedefte yayınlama ve doğrulama başladı.'; clearInterval(polling); polling = setInterval(getJobStatus, 5000); }
  catch (error) { jobStatus.textContent = error.message; }
  finally { event.target.disabled = false; }
});
document.querySelector('#verify-mail').addEventListener('click', async () => {
  try { const value = await api(`/api/jobs/${jobId.value}/verify-mail`, 'POST', endpoints()); jobProgress.textContent = JSON.stringify(value, null, 2); jobStatus.textContent = value.matching ? 'Kaynak ve hedef posta klasörleri, mesaj sayıları ve mesaj boyutları eşleşiyor. Şifreyle giriş ve yeni mesaj teslimi ayrıca sınanmalı.' : 'Posta sayıları farklı; ayrıntıları kontrol edin.'; }
  catch (error) { jobStatus.textContent = error.message; }
});

async function api(path, method = 'GET', body) {
  const response = await fetch(path, {method, headers: {'Content-Type': 'application/json', 'X-CSRF-Token': token}, body: body === undefined ? undefined : JSON.stringify(body)});
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'İşlem başarısız.');
  return data;
}
async function save(clear = false) {
  if (saving) return;
  saving = true;
  const buttons = [document.querySelector('#save'), document.querySelector('#clear')];
  buttons.forEach(b => b.disabled = true);
  try {
    const hosts = Object.fromEntries(['source', 'target'].map(side => [side, clear ? '' : form.elements[side + '.host'].value.trim()]));
    await api('/api/hosts', 'PUT', hosts);
    if (clear) ['source', 'target'].forEach(side => form.elements[side + '.host'].value = '');
    saved.textContent = clear ? 'Kayıtlı adresler temizlendi.' : 'Yalnızca sunucu adresleri kaydedildi.';
  } catch (error) { saved.textContent = error.message; }
  finally { saving = false; buttons.forEach(b => b.disabled = false); }
}
document.querySelector('#save').addEventListener('click', () => save());
document.querySelector('#clear').addEventListener('click', () => save(true));
api('/api/hosts').then(hosts => ['source', 'target'].forEach(side => {
  const field = form.elements[side + '.host'];
  if (!field.value) field.value = hosts[side];
})).catch(() => { saved.textContent = 'Kayıtlı adresler okunamadı.'; });

function paragraph(parent, text, className = '') {
  const node = document.createElement('p');
  node.textContent = text;
  node.className = className;
  parent.append(node);
}
function render(data) {
  results.replaceChildren();
  for (const [side, label] of [['source', 'Kaynak'], ['target', 'Hedef']]) {
    const result = data[side];
    const box = document.createElement('div'); box.className = 'result';
    const title = document.createElement('h3'); title.textContent = `${label} · SSH · ${result.status}`; title.className = result.status;
    box.append(title); paragraph(box, result.message);
    if (result.home) paragraph(box, 'Hesap home: ' + result.home);
    if (result.rsync_version) paragraph(box, result.rsync_version);
    for (const [name, available] of Object.entries(result.tools || {})) paragraph(box, `${name}: ${available ? 'PASS' : 'BLOCKED'}`);
    for (const [folder, state] of Object.entries(result.folders || {})) paragraph(box, `${folder}: ${state.directory && state.readable ? 'okunabilir dizin' : 'BLOCKED'} · Yazma yetkisi: ${state.writable ? 'var' : 'yok'}`);
    const quota = result.capacity?.quota;
    if (result.capacity) paragraph(box, 'Fiziksel boş disk: ' + (result.capacity.physical_free_bytes / 1024 ** 3).toFixed(2) + ' GiB');
    if (quota?.byte_limit > 0) paragraph(box, 'Hesapta kalan kota: ' + ((Number(quota.byte_limit) - Number(quota.bytes_used)) / 1024 ** 3).toFixed(2) + ' GiB');
    else if (result.capacity) paragraph(box, 'Hesap kota sınırı: NOT VERIFIED; aktarım bütçesi henüz hesaplanmadı.');
    if (result.email) paragraph(box, 'cPanel posta hesapları: ' + result.email.status + (result.email.mailbox_count === null ? '' : ' · ' + result.email.mailbox_count + ' hesap') + ' · Mesajlar ve giriş: NOT VERIFIED');
    for (const address of result.outbound || []) paragraph(box, 'Diğer sunucuya SSH: ' + (address.connected ? 'PASS' : 'BLOCKED') + (address.address ? ' · ' + address.address : ''));
    results.append(box);
  }
  paragraph(results, 'Doğrudan bağlantı: ' + data.direct_connection + (data.direction ? ' · ' + (data.direction === 'source_push' ? 'Kaynak hedefe gönderir' : 'Hedef kaynaktan çeker') : ''));
  paragraph(results, data.reason);
}
form.addEventListener('submit', async event => {
  event.preventDefault();
  const button = document.querySelector('#test');
  button.disabled = true; results.replaceChildren();
  status.textContent = 'SSH, rsync, kota ve iki yöndeki dış bağlantı kontrol ediliyor; dosya yazılmıyor…';
  const body = endpoints();
  try { render(await api('/api/connections', 'POST', body)); status.textContent = 'Bağlantı testi bitti. PASS bağlantı, aktarım onayı anlamına gelmez.'; }
  catch (error) { status.textContent = error.message; }
  finally {
    for (const side of ['source', 'target']) { body[side].password = ''; form.elements[`${side}.password`].value = ''; }
    button.disabled = false;
  }
});
