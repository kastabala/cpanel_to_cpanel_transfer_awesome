import type { ReactNode } from "react"
import { ExternalLink, FolderOpen, RefreshCw } from "lucide-react"
import { sideLabels, sides } from "@/components/panel-fields"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Empty, EmptyDescription, EmptyHeader, EmptyMedia, EmptyTitle } from "@/components/ui/empty"
import { Progress } from "@/components/ui/progress"
import { Spinner } from "@/components/ui/spinner"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { canResumePublication, errorText, inFlight, labels, mailFormatConflict, needsMonitor, numberFormat, phases, size, transferProgress, type Transfer } from "./model"

type HistoryProps = {
  records: Transfer[]
  loading: boolean
  refreshing: boolean
  status: string
  feedback: string
  busyRecords: ReadonlySet<string>
  onRefresh: () => void
  onFiles: (record: Transfer, trigger: HTMLButtonElement, pointer: boolean) => void
  onDelete: (record: Transfer, trigger: HTMLButtonElement, pointer: boolean) => void
  onRepeat: (record: Transfer, trigger: HTMLButtonElement, pointer: boolean) => void
  onUpdate: (record: Transfer) => void
  onStop: (record: Transfer) => void
  onCleanup: (record: Transfer) => void
}

export function History(props: HistoryProps) {
  const { records, loading, refreshing, status, feedback, onRefresh } = props
  return (
    <section aria-labelledby="history-heading" className="grid min-w-0 gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="history-heading">Aktarım geçmişi</h2>
        <Button id="refresh-history" type="button" variant="outline" size="lg" aria-disabled={refreshing || undefined} onClick={onRefresh}>
          {refreshing ? <Spinner aria-hidden="true" data-icon="inline-start" /> : <RefreshCw aria-hidden="true" data-icon="inline-start" />}
          {refreshing ? "Güncelleniyor…" : "Şimdi güncelle"}
        </Button>
      </div>
      <p id="history-status" className="text-sm text-muted-foreground">{status}</p>
      <p id="history-feedback" role="status" className={feedback ? "text-sm" : "sr-only"}>{feedback}</p>
      {records.length ? (
        <div className="overflow-hidden rounded-lg border bg-card">
          <Table className="history-table" role="table" aria-labelledby="history-heading">
            <TableHeader role="rowgroup" className="bg-muted/55">
              <TableRow role="row">{["Kaynak", "Hedef", "Durum", "Yedek", "İşlemler"].map(label =>
                <TableHead role="columnheader" scope="col" key={label}>{label}</TableHead>,
              )}</TableRow>
            </TableHeader>
            <TableBody id="history" role="rowgroup">
              {records.map(record => <HistoryRow key={record.id} record={record} {...props} />)}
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

function HistoryRow({ record, busyRecords, onFiles, onDelete, onRepeat, onUpdate, onStop, onCleanup, onRefresh }: HistoryProps & { record: Transfer }) {
  const reconnect = needsMonitor(record)
  const resume = canResumePublication(record)
  const retry = ["failed", "blocked", "stopped", "start_interrupted"].includes(record.stage) && !record.monitoring
  const removable = ["failed", "complete", "blocked", "stopped", "verification_required"].includes(record.stage) && !record.monitoring
  const busy = busyRecords.has(record.id)
  return (
    <TableRow role="row">
      {sides.map(side => (
        <Cell key={side} label={sideLabels[side]}>
          <strong className="font-semibold">{record[`${side}_username`] || "Önceki hesap"}</strong>
          <Detail>{record[`${side}_host`]}</Detail>
          {side === "source" && <Detail>{record.created_at ? new Date(record.created_at * 1000).toLocaleString("tr-TR") : "Önceki aktarım"}</Detail>}
        </Cell>
      ))}
      <Cell label="Durum"><TransferStatus record={record} /></Cell>
      <Cell label="Yedek">
        {record.drive_backup_id ? (
          <a className="inline-flex items-center gap-1.5 font-medium text-primary hover:underline" target="_blank"
            rel="noopener noreferrer" title={record.backup_name} href={`https://drive.google.com/drive/folders/${encodeURIComponent(record.drive_backup_id)}`}>
            Drive’da aç <ExternalLink className="size-3" aria-hidden="true" />
          </a>
        ) : <Detail>Henüz hazırlanmadı</Detail>}
        {record.files !== undefined && <Detail>{record.files.toLocaleString("tr-TR")} dosya · {size(record.bytes)}</Detail>}
      </Cell>
      <Cell label="İşlemler">
        <div className="row-actions flex flex-wrap gap-2">
          {record.stage !== "failed" && <Button type="button" size="sm" variant="outline" aria-haspopup="dialog" onClick={e => onFiles(record, e.currentTarget as HTMLButtonElement, e.detail > 0)}>Dosyalar</Button>}
          <Button type="button" size="sm" variant="outline" onClick={onRefresh}>Durumu al</Button>
          {(reconnect || retry) && (
            <Button type="button" size="sm" variant="outline" disabled={busy} aria-haspopup={resume && record.resume_ready ? "dialog" : undefined}
              onClick={e => onRepeat(record, e.currentTarget as HTMLButtonElement, e.detail > 0)}>
              {reconnect ? "İzlemeyi bağla" : resume ? "Yedekten devam et" : record.stage === "start_interrupted" ? "Başlatmayı tamamla" : "Tekrar dene"}
            </Button>
          )}
          {record.resume_ready && (reconnect || retry) && <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => onUpdate(record)}>Şifreleri güncelle</Button>}
          {record.monitoring && <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => onStop(record)}>Durdur</Button>}
          {record.stage === "complete" && record.target_cleanup?.cleaned === false && !record.monitoring &&
            <Button type="button" size="sm" variant="outline" disabled={busy} onClick={() => onCleanup(record)}>Geçici kopyaları temizle</Button>}
          {removable && <Button type="button" size="sm" variant="destructive" disabled={busy} aria-haspopup="dialog" onClick={e => onDelete(record, e.currentTarget as HTMLButtonElement, e.detail > 0)}>Sil</Button>}
        </div>
      </Cell>
    </TableRow>
  )
}

function Detail({ children, error }: { children?: ReactNode; error?: boolean }) {
  return children === undefined ? null : <small className={error ? "text-destructive" : "text-muted-foreground"}>{children}</small>
}

function TransferStatus({ record }: { record: Transfer }) {
  const resume = canResumePublication(record)
  const progress = inFlight.includes(record.stage) ? transferProgress(record) : null
  const target = record.last_status?.target
  const proof = record.mail_verification
  const label = record.stage === "running" && progress?.paused
    ? progress.stopped ? "İşlem durdu" : "Durum belirsiz"
    : labels[record.stage] || record.stage
  const tone = record.stage === "complete" ? "success"
    : record.stage === "failed" ? "error"
    : resume || progress?.paused || ["blocked", "stopped", "verification_required"].includes(record.stage) ? "warning" : "info"
  return (
    <>
      <Badge data-tone={tone}>{resume ? "Yedek hazır" : label}</Badge>
      {progress && <ProgressDetails record={record} progress={progress} />}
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
      ) : showCounts && Number.isFinite(remote?.files_done) && <Detail>{numberFormat.format(Number(remote?.files_done))} dosya işlendi</Detail>}
      {paused && <Detail error>{stopped ? "Uzak işlem çalışmıyor." : "Canlı ilerleme doğrulanamıyor. Son kayıt gösteriliyor."}</Detail>}
      {checkedAt && <Detail>Son sunucu yanıtı {new Date(checkedAt * 1000).toLocaleTimeString("tr-TR")}</Detail>}
    </>
  )
}
