export const numberFormat = new Intl.NumberFormat('tr-TR', {maximumFractionDigits: 1});
export function errorText(value: unknown) {
  const messages: Record<string, string> = {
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
export function size(bytes?: number) {
  if (bytes === undefined) return '';
  const unit = bytes < 1024 ? 0 : bytes < 1024 ** 2 ? 1 : bytes < 1024 ** 3 ? 2 : 3;
  return numberFormat.format(bytes / 1024 ** unit) + ' ' + ['B', 'KB', 'MB', 'GB'][unit];
}
export const labels: Record<string, string> = {preparing: 'Hazırlanıyor', prepared: 'Hazır', starting: 'Başlıyor', running: 'Aktarılıyor', files_complete: 'Postalar doğrulanıyor', complete: 'Tamamlandı', failed: 'Başlatılamadı', blocked: 'İnceleme gerekli', stopped: 'Durduruldu', start_interrupted: 'Durum kontrolü gerekli', verification_required: 'Doğrulama gerekli'};
export const phases: Record<string, string> = {hashing: 'Kaynak dosyaları taranıyor', archiving: 'Şifreli yedek hazırlanıyor', measuring_archive: 'Sıkıştırılmış yedek boyutu ölçülüyor', archive_ready: 'Yedek hazır, yükleme bekleniyor', indexing_backup: 'Drive klasörü hazırlanıyor', uploading: 'Drive’a yükleniyor', uploaded: 'Drive yedeği hazır', waiting_for_source: 'Hedef, kaynak yedeğini bekliyor', downloading: 'Drive’dan hedefe indiriliyor', staging: 'Arşiv açılıyor ve doğrulanıyor', staged_verified: 'Hedef ön kontrolleri yapılıyor', publishing: 'Dosyalar hedefe yerleştiriliyor', publishing_archive: 'Drive yedeği sonlandırılıyor', verifying_publication: 'Hedef dosyalarının bütünlüğü doğrulanıyor', complete: 'Dosyalar doğrulandı'};
export const inFlight = ['preparing', 'starting', 'running', 'start_interrupted', 'files_complete'];
export function needsMonitor(record: Transfer) {
  return ['running', 'files_complete'].includes(record.stage) && !record.monitoring;
}
export function transferProgress(record: Transfer) {
  const last = record.last_status;
  const waiting = last && ['waiting_for_source', 'prepared', 'drive_connection'].includes(last.target?.stage || "");
  const remote = waiting && last.source?.stage !== 'uploaded' ? last.source : last?.target;
  const stopped = remote?.worker_running === false && !['complete', 'uploaded', 'prepared', 'drive_connection'].includes(remote.stage);
  const checkedAt = remote?.checked_at || record.last_checked_at;
  const stale = checkedAt && Date.now() / 1000 - checkedAt > 45;
  const paused = record.stage !== 'preparing' && (!record.monitoring || (!remote?.checked_at && record.connection_error) || stopped || stale);
  return {remote, stopped, paused, checkedAt};
}
export function mailFormatConflict(record: Transfer) {
  const target = record.last_status?.target;
  return record.stage === 'blocked' && target?.stage === 'publication_blocked'
    && target.conflict_count === 1 && target.conflicts?.[0] === 'mail/mailbox_format.cpanel';
}
export function canResumePublication(record: Transfer) {
  const target = record.last_status?.target;
  return mailFormatConflict(record) || (record.stage === 'blocked'
    && (target?.stage === 'publication_blocked'
      || ['NEW_TARGET_FILE_REQUIRES_REVIEW', 'TARGET_MAIL_DATA_ALREADY_EXISTS', 'ARCHIVE_NOT_STAGED_AND_VERIFIED',
        'CPANEL_ADD_POP_FAILED', 'TARGET_MAILBOX_QUOTA_LIMIT'].includes(target?.error || "")));
}

type MailStats = { messages: number }
type Remote = {
  stage: string
  worker_running?: boolean
  checked_at?: number
  attempt?: number
  attempts?: number
  entries_done?: number
  total_entries?: number
  bytes_done?: number
  total_bytes?: number
  progress?: { bytes?: number; totalBytes?: number }
  files_done?: number
  files_verified?: number
  error?: string
  conflicts?: string[]
  conflict_count?: number
  preserved_target_paths?: string[]
  mail_quota_adjustments?: Record<string, { target_quota_mib: number }>
}

export type Transfer = {
  id: string
  stage: string
  folders?: string[]
  kind?: "replay"
  replay_ids?: string[]
  replay_available?: boolean
  replay_reason?: string
  origin_job_id?: string
  version?: number
  completed_at?: number
  original_host?: string
  original_username?: string
  original_port?: number
  original_ready?: boolean
  target_ready?: boolean
  alternate?: boolean
  cleaned?: boolean
  partial?: boolean
  progress?: string
  review?: { added: number; missing: number; changed: number; mailboxes_created: number }
  preview?: {
    digest: string
    additions: number
    identical: number
    conflict_count: number
    conflicts: string[]
    mailboxes: { email: string; exists: boolean }[]
    format_change: boolean
    quotas: string[]
  }
  source_host?: string
  source_username?: string
  source_port?: number
  target_host?: string
  target_username?: string
  target_port?: number
  created_at?: number
  monitoring?: boolean
  resume_ready?: boolean
  delete_needs_connection?: boolean
  last_checked_at?: number
  last_error?: string
  connection_error?: string
  last_status?: { source?: Remote; target?: Remote }
  mail_verification?: { matching?: boolean; quota_exceeded?: boolean; source?: MailStats; target?: MailStats }
  target_cleanup?: { cleaned?: boolean }
  drive_folder_id?: string
  drive_backup_id?: string
  backup_name?: string
  files?: number
  bytes?: number
}

export const replayLabels = {
  prepare: "Yedekten tekrar aktar",
  approve: "Planı incele",
  recheck: "Yeniden kontrol et",
  stop: "Denemeyi durdur",
  reconnect: "Yeniden bağlan",
  verify: "Sonucu doğrula",
  close: "İncelemeyi kapat",
  cleanup: "Geçici kopyaları temizle",
}

export type ReplayAction = keyof typeof replayLabels

export function replayActions(record: Transfer): ReplayAction[] {
  const { stage, monitoring } = record
  if (record.kind !== "replay") return stage === "complete" && record.replay_available && !monitoring ? ["prepare"] : []
  const actions: ReplayAction[] = []
  if (["preparing", "publishing", "reconciling", "stopping"].includes(stage)) {
    if (!monitoring) actions.push("reconnect")
    if (stage !== "stopping") actions.push("stop")
  } else if (!monitoring) {
    if (stage === "blocked" || stage === "awaiting_approval") {
      if (record.preview) actions.push("approve")
      actions.push("recheck")
      if (stage !== "blocked" || !record.cleaned) actions.push("stop")
    } else if (stage === "verification_required") {
      actions.push("verify")
      if (record.partial) actions.push("close")
    } else if (["complete", "failed", "stopped"].includes(stage) && !record.cleaned) actions.push("cleanup")
  }
  return actions
}

export function reviewText({ review }: Transfer) {
  if (review) return `${review.added} öğe eklendi · ${review.missing} eksik · ${review.changed} farklı · ${review.mailboxes_created} posta kutusu oluşturuldu.`
}

export function repeatAction(record: Transfer) {
  if (needsMonitor(record)) return "reconnect"
  return canResumePublication(record) ? "resume-publication" : "retry"
}

export const repeatFeedback = {
  reconnect: "Mevcut aktarım izleniyor.",
  "resume-publication": "Hazır yedekten hedefe yerleştirme sürüyor.",
  retry: "Mevcut aktarım yeniden başlatıldı.",
}

export const pendingLabels = {
  start: "Kontrol ediliyor…",
  retry: "Yeniden deneniyor…",
  reconnect: "İzleme bağlanıyor…",
  "resume-publication": "Hedef kontrol ediliyor…",
  stop: "Durdurma isteği gönderiliyor…",
  status: "Durum alınıyor…",
  cleanup: "Geçici kopyalar temizleniyor…",
}

export type RowAction = Exclude<keyof typeof pendingLabels, "start">
