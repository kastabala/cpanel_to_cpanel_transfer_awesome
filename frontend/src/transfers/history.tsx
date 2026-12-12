import { Fragment, type ReactNode } from "react"
import { ChevronDown, ExternalLink, FolderOpen, RefreshCw } from "lucide-react"
import { sideLabels, sides } from "@/components/panel-fields"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty"
import { Progress } from "@/components/ui/progress"
import { Spinner } from "@/components/ui/spinner"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { canResumePublication, errorText, inFlight, labels, mailFormatConflict, needsMonitor, numberFormat, pendingLabels, phases,
  replayActions, replayLabels, reviewText, size, transferProgress, type ReplayAction, type RowAction, type Transfer } from "./model"

type HistoryProps = {
  records: Transfer[]
  loading: boolean
  refreshing: boolean
  status: string
  busyRecords: ReadonlyMap<string, RowAction>
  rowFeedback: Record<string, { text: string; error?: boolean; stage?: string; stopPending?: boolean }>
  onRefresh: () => void
  onRowRefresh: (record: Transfer) => void
  onFiles: (record: Transfer, trigger: HTMLButtonElement, pointer: boolean) => void
  onDelete: (record: Transfer, trigger: HTMLButtonElement, pointer: boolean) => void
  onRepeat: (record: Transfer, trigger: HTMLButtonElement, pointer: boolean) => void
  onReplay: (record: Transfer, action: ReplayAction, trigger: HTMLButtonElement, pointer: boolean) => void
  onUpdate: (record: Transfer) => void
  onStop: (record: Transfer) => void
  onCleanup: (record: Transfer) => void
}

function groupHistory(records: Transfer[]) {
  // The API returns newest first. Keep the whole group at its newest activity.
  const groups = new Map<string, { origin?: Transfer; attempts: Transfer[] }>()
  for (const record of records) {
    const id = record.origin_job_id || record.id
    let group = groups.get(id)
    if (!group) {
      group = { attempts: [] }
      groups.set(id, group)
    }
    if (record.kind === "replay") group.attempts.push(record)
    else group.origin = record
  }
  return groups
}

export function History(props: HistoryProps) {
  const { records, loading, refreshing, status, onRefresh } = props
  return (
    <section aria-labelledby="history-heading" className="grid min-w-0 gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="history-heading">Aktarım geçmişi</h2>
        <Button id="refresh-history" type="button" variant="outline" size="lg" disabled={refreshing} onClick={onRefresh}>
          {refreshing ? <Spinner aria-hidden="true" data-icon="inline-start" /> : <RefreshCw aria-hidden="true" data-icon="inline-start" />}
          {refreshing ? "Güncelleniyor…" : "Şimdi güncelle"}
        </Button>
      </div>
      <p id="history-status" className="text-sm text-muted-foreground">{status}</p>
      {records.length ? (
        <div className="overflow-hidden rounded-lg border bg-card">
          <Table className="history-table" role="table" aria-labelledby="history-heading">
            <TableHeader role="rowgroup" className="bg-muted/55">
              <TableRow role="row">{["Kaynak", "Hedef", "Durum", "Yedek", "İşlemler"].map(label =>
                <TableHead role="columnheader" scope="col" key={label}>{label}</TableHead>,
              )}</TableRow>
            </TableHeader>
            <TableBody id="history" role="rowgroup">
              {Array.from(groupHistory(records), ([id, { origin, attempts }]) => (
                <Fragment key={id}>
                  {origin && <HistoryRow record={origin} linked={attempts.length > 0} {...props} />}
                  {attempts.length > 0 && (
                    <TableRow role="row" className="bg-muted/30">
                      <TableCell role="cell" colSpan={5}>
                        <Collapsible key={attempts[0].id} defaultOpen>
                          <CollapsibleTrigger render={<Button variant="ghost" size="sm" />} className="group">
                            <ChevronDown data-icon="inline-start" aria-hidden="true" className="-rotate-90 group-aria-expanded:rotate-0" />
                            Tekrar aktarımlar ({attempts.length})
                          </CollapsibleTrigger>
                          <CollapsibleContent>
                            <ul className="mt-2 flex flex-col divide-y rounded-lg border bg-card">
                              {attempts.map(attempt => <HistoryRow key={attempt.id} record={attempt} {...props} />)}
                            </ul>
                          </CollapsibleContent>
                        </Collapsible>
                      </TableCell>
                    </TableRow>
                  )}
                </Fragment>
              ))}
            </TableBody>
          </Table>
        </div>
      ) : (
        <Empty id="history" className="border bg-card">
          <EmptyHeader>
            <EmptyMedia variant="icon">{loading ? <Spinner aria-hidden="true" /> : <FolderOpen aria-hidden="true" />}</EmptyMedia>
            <EmptyTitle>{loading ? "Geçmiş yükleniyor" : status.includes("bağlantı kesildi") ? "Geçmişe ulaşılamıyor" : "Henüz aktarım yok"}</EmptyTitle>
            {!loading && !status.includes("bağlantı kesildi") && <EmptyDescription>Başlattığınız aktarımlar burada listelenir.</EmptyDescription>}
          </EmptyHeader>
        </Empty>
      )}
    </section>
  )
}

function Cell({ label, children }: { label: string; children: ReactNode }) {
  return (
    <TableCell role="cell" className="align-top">
      <span className="history-mobile-label" aria-hidden="true">{label}</span>
      <div className="flex min-w-0 flex-col items-start gap-1.5">{children}</div>
    </TableCell>
  )
}

function replayDeleteHint(record: Transfer) {
  if (record.monitoring) return "İşlem sürerken silinemez."
  if (["complete", "failed", "stopped", "blocked"].includes(record.stage) && record.cleaned) return
  if (["complete", "failed", "stopped"].includes(record.stage)) return "Önce geçici kopyaları temizleyin."
  if (["awaiting_approval", "blocked"].includes(record.stage)) return "Silmek için önce denemeyi durdurun."
  return "Silmek için önce işlem sonucunu doğrulayın."
}

function HistoryRow({ record, linked, busyRecords, rowFeedback, onFiles, onDelete, onRepeat, onReplay, onUpdate, onStop, onCleanup, onRowRefresh }: HistoryProps & { record: Transfer; linked?: boolean }) {
  const replay = record.kind === "replay"
  const reconnect = needsMonitor(record)
  const resume = canResumePublication(record)
  const retry = !replay && ["failed", "blocked", "stopped", "start_interrupted"].includes(record.stage) && !record.monitoring
  const protectedOrigin = linked || Boolean(record.replay_ids?.length)
  const deleteHint = protectedOrigin ? "Önce bağlı denemeleri silin." : replay ? replayDeleteHint(record) : undefined
  const showDelete = replay || (!record.monitoring && ["failed", "complete", "blocked", "stopped", "verification_required"].includes(record.stage))
  const action = busyRecords.get(record.id)
  const feedback = rowFeedback[record.id]
  const showFeedback = feedback?.text && (!feedback.stage || feedback.stage === record.stage)
  const stopPending = Boolean(showFeedback && feedback.stopPending)
  const repeating = action === "retry" || action === "reconnect" || action === "resume-publication"
  const status = (
    <div className="flex min-w-0 flex-col items-start gap-1.5">
      {replay ? <ReplayStatus record={record} /> : <TransferStatus record={record} />}
      <span role="status" className={showFeedback && !action ? "text-xs" : "sr-only"}>
        {action ? pendingLabels[action] : showFeedback && <Detail error={feedback.error}>{feedback.text}</Detail>}
      </span>
    </div>
  )
  const actions = (
    <div className="row-actions flex flex-wrap gap-2" aria-busy={action !== undefined}>
      {replayActions(record).map(operation => (
        <Button key={operation} type="button" size="sm" disabled={action !== undefined} aria-haspopup="dialog"
          variant={operation === "prepare" || operation === "approve" ? "default" : "outline"}
          onClick={e => onReplay(record, operation, e.currentTarget as HTMLButtonElement, e.detail > 0)}>
          {replayLabels[operation]}
        </Button>
      ))}
      {record.stage !== "failed" && (!replay || record.preview) && <Button type="button" size="sm" variant="outline" aria-haspopup="dialog" onClick={e => onFiles(record, e.currentTarget as HTMLButtonElement, e.detail > 0)}>Dosyalar</Button>}
      <Button type="button" size="sm" variant="outline" disabled={action === "status"} onClick={() => onRowRefresh(record)}>
        {action === "status" && <Spinner aria-hidden="true" data-icon="inline-start" />}{action === "status" ? pendingLabels.status : "Durumu al"}
      </Button>
      {(reconnect || retry || repeating) && (
        <Button type="button" size="sm" variant="outline" disabled={action !== undefined} aria-haspopup={resume && record.resume_ready ? "dialog" : undefined}
          onClick={e => onRepeat(record, e.currentTarget as HTMLButtonElement, e.detail > 0)}>
          {repeating && <Spinner aria-hidden="true" data-icon="inline-start" />}
          {repeating ? pendingLabels[action] : reconnect ? "İzlemeyi bağla" : resume ? "Yedekten devam et" : record.stage === "start_interrupted" ? "Başlatmayı tamamla" : "Tekrar dene"}
        </Button>
      )}
      {record.resume_ready && (reconnect || retry) && <Button type="button" size="sm" variant="outline" disabled={action !== undefined} onClick={() => onUpdate(record)}>Şifreleri güncelle</Button>}
      {!replay && (record.monitoring || action === "stop") && <Button type="button" size="sm" variant="outline" disabled={action !== undefined || stopPending} onClick={() => onStop(record)}>
        {action === "stop" && <Spinner aria-hidden="true" data-icon="inline-start" />}{action === "stop" ? pendingLabels.stop : stopPending ? "Sunucu bekleniyor…" : "Durdur"}
      </Button>}
      {!replay && record.stage === "complete" && record.target_cleanup?.cleaned === false && !record.monitoring &&
        <Button type="button" size="sm" variant="outline" disabled={action !== undefined} onClick={() => onCleanup(record)}>
          {action === "cleanup" && <Spinner aria-hidden="true" data-icon="inline-start" />}{action === "cleanup" ? pendingLabels.cleanup : "Geçici kopyaları temizle"}
        </Button>}
      {showDelete && <Button type="button" size="sm" variant="destructive" disabled={action !== undefined || !!deleteHint}
        aria-haspopup="dialog" onClick={e => onDelete(record, e.currentTarget as HTMLButtonElement, e.detail > 0)}>
        {protectedOrigin ? "İlk aktarımı sil" : "Sil"}
      </Button>}
      {deleteHint && <div className="basis-full"><Detail>{deleteHint}</Detail></div>}
    </div>
  )
  if (replay) return (
    <li id={`job-${record.id}`} tabIndex={-1}
      className="grid gap-3 p-3 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring md:grid-cols-[1fr_1.3fr_1.25fr]">
      <div className="flex min-w-0 flex-col gap-1">
        <strong>{record.target_username}@{record.target_host}{record.target_port && record.target_port !== 22 ? `:${record.target_port}` : ""}</strong>
        <Detail>{record.created_at && new Date(record.created_at * 1000).toLocaleString("tr-TR")}</Detail>
      </div>
      {status}
      <div>{actions}</div>
    </li>
  )
  return (
    <TableRow role="row" id={`job-${record.id}`} tabIndex={-1}>
      {sides.map(side => (
        <Cell key={side} label={sideLabels[side]}>
          <strong className="font-semibold">{record[`${side}_username`] || "Önceki hesap"}</strong>
          <Detail>{record[`${side}_host`]}</Detail>
          {side === "source" && <Detail>{record.created_at ? new Date(record.created_at * 1000).toLocaleString("tr-TR") : "Önceki aktarım"}</Detail>}
        </Cell>
      ))}
      <Cell label="Durum">{status}</Cell>
      <Cell label="Yedek">
        {record.drive_backup_id ? (
          <a className="inline-flex items-center gap-1.5 font-medium text-primary hover:underline" target="_blank"
            rel="noopener noreferrer" title={record.backup_name} href={`https://drive.google.com/drive/folders/${encodeURIComponent(record.drive_backup_id)}`}>
            Drive’da aç <ExternalLink className="size-3" aria-hidden="true" />
          </a>
        ) : <Detail>Henüz hazırlanmadı</Detail>}
        {record.files !== undefined && <Detail>{record.files.toLocaleString("tr-TR")} dosya · {size(record.bytes)}</Detail>}
        {record.stage === "complete" && !record.replay_available && <Detail>{record.replay_reason || "Tekrar aktarım için yedek bilgileri eksik."}</Detail>}
      </Cell>
      <Cell label="İşlemler">{actions}</Cell>
    </TableRow>
  )
}

function Detail({ children, error }: { children?: ReactNode; error?: boolean }) {
  return children === undefined ? null : <small className={error ? "text-destructive" : "text-muted-foreground"}>{children}</small>
}

function ReplayStatus({ record }: { record: Transfer }) {
  const replayStages: Record<string, string> = {
    awaiting_approval: "Yayın onayı bekliyor", publishing: "Yayınlanıyor", stopping: "Durduruluyor",
    reconciling: "Sonuç kontrol ediliyor", failed: "Başarısız", blocked: "Yayın engellendi",
  }
  const tone = record.stage === "complete" ? "success" : record.stage === "failed" ? "error"
    : ["blocked", "verification_required", "stopped"].includes(record.stage) ? "warning" : "info"
  return (
    <>
      <Badge data-tone={tone}>{replayStages[record.stage] || labels[record.stage]}</Badge>
      {record.completed_at && <Detail>Doğrulanan bitiş · {new Date(record.completed_at * 1000).toLocaleString("tr-TR")}</Detail>}
      {record.progress && <Detail>{record.progress}</Detail>}
      {record.last_error && <Detail error>{errorText(record.last_error)}</Detail>}
      {!!record.preview?.conflict_count && <Detail error>{record.preview.conflict_count} çakışma var.</Detail>}
      <Detail>{reviewText(record)}</Detail>
    </>
  )
}

function TransferStatus({ record }: { record: Transfer }) {
  const resume = canResumePublication(record)
  const progress = inFlight.includes(record.stage) ? transferProgress(record) : null
  const target = record.last_status?.target
  const proof = record.mail_verification
  const label = record.stage === "running" && progress?.paused
    ? progress.stopped ? "İşlem durdu" : "Durum belirsiz"
    : record.stage === "files_complete" && progress?.paused ? "Posta doğrulaması bekleniyor"
    : labels[record.stage] || record.stage
  const tone = record.stage === "complete" ? "success"
    : record.stage === "failed" ? "error"
    : resume || progress?.paused || ["blocked", "stopped", "verification_required"].includes(record.stage) ? "warning" : "info"
  return (
    <>
      <Badge data-tone={tone}>{resume ? "Yedek hazır" : label}</Badge>
      {progress && <ProgressDetails record={record} progress={progress} />}
      {record.stage === "files_complete" && <Detail>{progress?.paused ? "Dosyalar doğrulandı." : "Dosyalar doğrulandı · Posta kontrol ediliyor."}</Detail>}
      {proof?.matching && <Detail>{proof.target?.messages} posta mesajı doğrulandı</Detail>}
      {record.target_cleanup?.cleaned === false && <Detail>Hedefteki geçici kopyalar henüz temizlenmedi.</Detail>}
      {Object.entries(target?.mail_quota_adjustments || {}).map(([address, quota]) =>
        <Detail key={address}>{address} · Hedef posta kotası {size(quota.target_quota_mib * 1024 ** 2)}</Detail>,
      )}
      {record.stage === "verification_required" && target?.stage === "complete" && (
        <>
          <Detail>{numberFormat.format(target.files_verified ?? 0)} dosya doğrulandı.</Detail>
          {proof?.source && proof?.target && <Detail error>Posta mesajları: kaynak {numberFormat.format(proof.source.messages)}, hedef {numberFormat.format(proof.target.messages)}.</Detail>}
        </>
      )}
      {target?.preserved_target_paths?.map((path, index) => <Detail key={index}>Hedefte korundu: {path} · Kaynak kopyası yedekte.</Detail>)}
      {proof?.quota_exceeded && <Detail error>Posta kotası aşılmış</Detail>}
      {resume && (mailFormatConflict(record) || target?.stage === "blocked") ? (
        <Detail>{mailFormatConflict(record) ? "Hedefin posta biçimi farklı. Yedekten devam edebilirsiniz." : "Hedefte yeni dosya oluştu. Yedekten devam ederken yeniden kontrol edilecek."}</Detail>
      ) : target?.stage === "publication_blocked" && target.conflicts?.length ? (
        <Detail error>{target.conflict_count} hedef dosyası farklı. İlk çakışma: {target.conflicts[0]}</Detail>
      ) : (record.last_error || record.connection_error) && <Detail error>{errorText(record.last_error || record.connection_error)}</Detail>}
      {/Yedekleme bağlantısı|Google Drive bağlantısı|Yedekleme klasörü/.test(record.last_error || "") &&
        <Button render={<a href="/settings" />} size="sm" variant="outline">Teknik ayarlar</Button>}
    </>
  )
}

function ProgressDetails({ record, progress }: { record: Transfer; progress: ReturnType<typeof transferProgress> }) {
  const { remote, stopped, paused, checkedAt } = progress
  const showCounts = record.stage !== "files_complete"
  const entries = Number.isFinite(remote?.entries_done) && Number(remote?.total_entries) > 0
  const done = entries ? remote?.entries_done : remote?.bytes_done ?? remote?.progress?.bytes
  const total = Number(entries ? remote?.total_entries : remote?.total_bytes ?? remote?.progress?.totalBytes)
  const phase = remote?.stage && showCounts
    ? remote.stage === "retrying_archive"
      ? `Kaynak değişti, yedek yeniden hazırlanıyor (${remote.attempt}/${remote.attempts})`
      : phases[remote.stage] || "Sunucu durumu bekleniyor"
    : record.stage === "preparing" ? "SSH, Drive ve boş alan kontrol ediliyor."
    : record.stage === "starting" || (record.stage === "running" && !remote) ? "Sunucudan ilk durum bekleniyor." : undefined
  const value = Math.max(0, Math.min(Number(done), total))
  return (
    <>
      <Detail>{phase}</Detail>
      {showCounts && Number.isFinite(done) && total > 0 ? (
        <>
          <div className="w-full max-w-64"><Progress value={value} max={total} label={phases[remote?.stage || ""] || "Aşama ilerlemesi"} /></div>
          <Detail>
            {entries ? `${numberFormat.format(Number(done))} / ${numberFormat.format(total)} öğe` : `${size(done)} / ${size(total)}`}
            {" · %"}{Math.floor(value * 100 / total)}
          </Detail>
        </>
      ) : showCounts && Number.isFinite(remote?.files_done) ? <Detail>{numberFormat.format(Number(remote?.files_done))} dosya işlendi</Detail>
        : !paused && <Spinner aria-label="Sunucu durumu bekleniyor" />}
      {paused && <Detail error>{stopped ? "Uzak işlem çalışmıyor." : "Canlı ilerleme doğrulanamıyor. Son kayıt gösteriliyor. Aktarım sunucuda devam ediyor olabilir."}</Detail>}
      {checkedAt && <Detail>Son sunucu yanıtı {new Date(checkedAt * 1000).toLocaleTimeString("tr-TR")}</Detail>}
    </>
  )
}
