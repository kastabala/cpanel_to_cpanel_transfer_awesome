import { useEffect, useRef, useState, type FormEvent } from "react"
import { api, ApiError, errorMessage } from "@/lib/api"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Field, FieldGroup, FieldLabel, FieldLegend, FieldSet } from "@/components/ui/field"
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Spinner } from "@/components/ui/spinner"
import { input, sideLabels, sides, TextField } from "@/components/panel-fields"
import { errorText, replayActions, replayLabels, reviewText, size, type ReplayAction, type Transfer } from "./model"

export type RowDialog = ({ type: "files" | "delete" | "resume" } | { type: "replay"; action: ReplayAction }) & {
  record: Transfer
  trigger: HTMLButtonElement
  pointer: boolean
}

type DialogProps = {
  dialog: RowDialog
  onClose: (removed?: boolean) => void
}

type FilePage = {
  offset: number
  total: number
  entries: { path: string; type: string; size?: number }[]
}

const pageSize = 100

export function FilesDialog({ dialog: { record, pointer }, onClose }: DialogProps) {
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState<FilePage>()
  const [error, setError] = useState("")
  const closeButton = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    let current = true
    api<FilePage>(`/api/jobs/${record.id}/files?offset=${offset}`).then(result => {
      if (current) setPage(result)
    }).catch(error => { if (current) setError(errorMessage(error)) })
    return () => { current = false }
  }, [record.id, offset])

  function move(next: number) {
    setPage(undefined)
    setError("")
    setOffset(next)
  }

  return (
    <Dialog open onOpenChange={open => { if (!open) onClose() }}>
      <DialogContent id="file-dialog" className="file-dialog" data-panel-motion={pointer ? "pointer" : "instant"} showCloseButton={false}
        initialFocus={() => closeButton.current} finalFocus="none">
        <DialogHeader>
          <DialogTitle>{record.kind === "replay" ? "Yedekteki dosyalar" :
            ["complete", "files_complete", "verification_required"].includes(record.stage) ? "Hedefte doğrulanan dosyalar" : "Kaynak dosya listesi"}</DialogTitle>
          <DialogDescription className="break-text">{record.source_username || "Önceki hesap"}{record.source_host && "@" + record.source_host}</DialogDescription>
        </DialogHeader>
        {error ? <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert> : (
          <p id="file-status" role="status" className="flex items-center gap-2 text-muted-foreground">
            {page ? `${page.entries.length ? page.offset + 1 : 0}–${Math.min(page.offset + page.entries.length, page.total)} / ${page.total.toLocaleString("tr-TR")} öğe`
              : <><Spinner aria-hidden="true" /> Dosya listesi okunuyor…</>}
          </p>
        )}
        {page && <ol id="file-list" start={page.offset + 1} className="file-list">
          {page.entries.map((entry, index) => (
            <li key={index}>
              <div className="flex flex-wrap items-baseline justify-between gap-x-3">
                <code className="min-w-0 break-text">{entry.path}</code>
                <small className="text-muted-foreground">{entry.type === "symlink" ? "Sembolik bağ" : size(entry.size)}</small>
              </div>
            </li>
          ))}
        </ol>}
        <DialogFooter>
          <Button id="previous-files" type="button" variant="outline" disabled={!page || offset === 0} onClick={() => move(offset - pageSize)}>Önceki</Button>
          <Button id="next-files" type="button" variant="outline" disabled={!page || offset + pageSize >= page.total} onClick={() => move(offset + pageSize)}>Sonraki</Button>
          <DialogClose render={<Button id="close-files" type="button" variant="secondary" ref={closeButton} />}>Kapat</DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

export function TransferAlert({ dialog: { type, pointer, record }, onClose, onResume, onDeleted }: DialogProps & {
  onResume: () => void
  onDeleted: () => void
}) {
  const deleting = type === "delete"
  const needsConnection = deleting && record.delete_needs_connection
  const cancel = useRef<HTMLButtonElement>(null)
  const submitting = useRef(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const account = (side: typeof sides[number]) => [record[`${side}_username`], record[`${side}_host`]].filter(Boolean).join("@")

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting.current) return
    if (!deleting) {
      onClose()
      onResume()
      return
    }
    const form = event.currentTarget
    const connections = needsConnection ? Object.fromEntries(sides.map(side => {
      const field = input(form, side + "-password")
      const password = field.value
      field.value = ""
      return [side, { host: record[`${side}_host`], username: record[`${side}_username`], port: record[`${side}_port`] || 22, password }]
    })) : undefined
    submitting.current = true
    setBusy(true)
    setError("")
    try {
      await api(`/api/jobs/${record.id}`, "DELETE", { confirmed: true, connections })
      onClose(true)
      onDeleted()
    } catch (error) {
      setError(errorMessage(error))
    } finally {
      submitting.current = false
      setBusy(false)
    }
  }

  return (
    <AlertDialog open onOpenChange={open => { if (!open && !submitting.current) onClose() }}>
      <AlertDialogContent id={deleting ? "delete-dialog" : "resume-dialog"} data-panel-motion={pointer ? "pointer" : "instant"} initialFocus={() => cancel.current} finalFocus="none">
        <AlertDialogHeader>
          <AlertDialogTitle>{deleting ? record.kind === "replay" ? "Denemeyi sil" : "Aktarımı sil" : "Yedekten devam et"}</AlertDialogTitle>
          <AlertDialogDescription id={deleting ? "delete-description" : undefined} className="break-text">
            {deleting && record.kind === "replay" ? (
              <>{account("target")} için {record.created_at ? new Date(record.created_at * 1000).toLocaleString("tr-TR") + " tarihinde başlatılan" : "seçilen"} deneme ve kayıtlı bağlantısı silinecek. İlk aktarım ve ortak Drive yedeği korunacak.</>
            ) : deleting ? (
              <>{account("source")} → {account("target")} aktarım kaydı silinecek.
                {(record.drive_folder_id || record.drive_backup_id) && " Varsa ilgili Drive yedeği Çöp Kutusu’na taşınacak."}</>
            ) : "Panel hedefi yeniden kontrol edecek ve uygun dosyaları hazır yedekten yerleştirecek."}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <form className="grid gap-4" autoComplete="off" onSubmit={submit}>
          {needsConnection && <div className="grid gap-3">
            <p className="text-sm text-muted-foreground">Bu kaydın sunucularda durduğunu doğrulamak için şifreleri girin.</p>
            {sides.map(side => <TextField key={side} label={sideLabels[side] + " şifresi"} id={"delete-" + side + "-password"} name={side + "-password"}
              type="password" autoComplete="off" required maxLength={4096} disabled={busy} />)}
          </div>}
          {error && <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>}
          <AlertDialogFooter>
            <AlertDialogCancel ref={cancel} disabled={busy}>İptal</AlertDialogCancel>
            <AlertDialogAction type="submit" variant={deleting ? "destructive" : "default"} disabled={busy}
              data-agent-confirm={deleting ? "Sil · " + account("target") : undefined}>
              {busy && <Spinner aria-hidden="true" data-icon="inline-start" />}{busy ? "Siliniyor…" : deleting ? "Sil" : "Devam et"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </form>
      </AlertDialogContent>
    </AlertDialog>
  )
}

const replaySubmit = {
  prepare: "Hazırlığı başlat",
  recheck: "Hazırlığı yenile",
  approve: "Yayını onayla",
  stop: "Durdur",
  reconnect: "Bağlan",
  verify: "Doğrula",
  close: "Başarısız olarak kapat",
  cleanup: "Kopyaları temizle",
}

function ReplayCheck({ label, checked, onChange }: { label: string; checked: boolean; onChange: (value: boolean) => void }) {
  return (
    <Field orientation="horizontal">
      <FieldLabel>
        <Checkbox checked={checked} onCheckedChange={next => onChange(next === true)} />
        {label}
      </FieldLabel>
    </Field>
  )
}

function ReplayPreview({ record }: { record: Transfer }) {
  const plan = record.preview
  if (!plan) return null
  return (
    <div className="grid gap-2">
      <strong>{plan.additions} öğe eklenecek · {plan.identical} öğe korunacak</strong>
      {plan.format_change && <p>Hedefin posta biçimi değiştirilecek.</p>}
      {plan.mailboxes.map(box => <p key={box.email}>{box.email} · {box.exists ? "Posta kutusu korunacak" : "Posta kutusu oluşturulacak"}</p>)}
      {plan.quotas.map(quota => <p key={quota}>Posta kotası · {quota}</p>)}
      {plan.conflict_count > 0 && (
        <Alert variant="destructive"><AlertDescription>
          {plan.conflict_count} çakışma var. Hiçbir klasör yayınlanamaz.
          {plan.conflict_count > plan.conflicts.length && ` İlk ${plan.conflicts.length} çakışma gösteriliyor.`}
          <ul>{plan.conflicts.map(path => <li key={path}>{path}</li>)}</ul>
        </AlertDescription></Alert>
      )}
    </div>
  )
}

function takePassword(form: HTMLFormElement, name: string) {
  const field = input(form, name)
  if (!field) return
  const password = field.value
  field.value = ""
  return password || undefined
}

function accountName(record: Transfer, side: "original" | "target") {
  return `${record[`${side}_username`]}@${record[`${side}_host`]}:${record[`${side}_port`] || 22}`
}

export function ReplayDialog({ dialog: { record, action, pointer }, onClose, current, origin, refresh }: {
  dialog: Extract<RowDialog, { type: "replay" }>
  onClose: (replayId?: string) => void
  current?: Transfer
  origin?: Transfer
  refresh: () => Promise<void>
}) {
  const creating = action === "prepare"
  const preparing = creating || action === "recheck"
  const reviewing = action === "approve"
  const submitting = useRef(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [uncertain, setUncertain] = useState(false)
  const [alternate, setAlternate] = useState(Boolean(record.alternate))
  const [replaceTarget, setReplaceTarget] = useState(false)
  const [confirmed, setConfirmed] = useState(false)
  const [destination, setDestination] = useState({ host: "", username: "", port: "22" })
  const backup = origin || record
  const started = creating ? record.created_at : origin?.created_at
  const originalReady = current?.original_ready ?? record.original_ready
  const original = accountName(record, creating ? "target" : "original")
  const target = creating && alternate ? `${destination.username.trim()}@${destination.host.trim()}:${destination.port}` : accountName(record, "target")
  const stale = !current || current.version !== record.version || current.preview?.digest !== record.preview?.digest ||
    !replayActions(current).includes(action)
  const blocked = reviewing && (current?.stage !== "awaiting_approval" || !current.preview?.digest || current.preview.conflict_count !== 0)
  const consent = preparing ? "Hazırlığa ve belirtilen hesapların erişimine izin veriyorum."
    : reviewing ? "Posta teslimini ve diğer yazmaları durdurdum. Yayın bitene kadar kapalı tutacağım."
    : action === "close" ? "Kısmi sonucu ve yapılan değişiklikleri inceledim." : ""
  const disabled = busy || stale || uncertain || blocked || (!!consent && !confirmed)

  function changeTarget(key: keyof typeof destination, value: string) {
    setDestination(previous => ({ ...previous, [key]: value }))
    setConfirmed(false)
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting.current || disabled) return
    const form = event.currentTarget
    const original_password = takePassword(form, "original_password")
    const target_password = takePassword(form, "target_password")
    const path = `/api/jobs/${record.id}/replay`
    const body = creating ? {
      confirmed: true, request_id: crypto.randomUUID().replaceAll("-", ""), original_password,
      target: alternate ? { host: destination.host.trim(), username: destination.username.trim(),
        port: Number(destination.port), password: target_password } : undefined,
    } : {
      version: record.version, original_password, target_password,
      confirmed: confirmed || undefined, writes_paused: reviewing || undefined,
      digest: reviewing ? record.preview?.digest : undefined,
    }
    submitting.current = true
    setBusy(true)
    setError("")
    setConfirmed(false)
    try {
      const result = await api<{ id: string }>(creating ? path : `${path}/${action}`, "POST", body)
      await refresh()
      onClose(result.id)
    } catch (reason) {
      if (reason instanceof ApiError && reason.status < 500) setError(errorText(errorMessage(reason)))
      else {
        setUncertain(true)
        setError("İsteğin sonucu alınamadı. Yeni bir işlem yapmadan önce geçmişi kontrol edin.")
      }
      await refresh()
    } finally {
      submitting.current = false
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={open => { if (!open && !submitting.current) onClose() }}>
      <DialogContent showCloseButton={false} initialFocus="content" finalFocus="none" data-panel-motion={pointer ? "pointer" : "instant"}
        className="break-text max-h-[90dvh] grid-rows-[auto_minmax(0,1fr)_auto] sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>{replayLabels[action]}</DialogTitle>
          <DialogDescription>{creating ? "İlk hedef" : "Hedef"} · {accountName(record, "target")}</DialogDescription>
        </DialogHeader>
        <form id="replay-form" className="min-h-0 overflow-y-auto overscroll-contain p-1" autoComplete="off" aria-busy={busy} onSubmit={submit}>
          <FieldSet disabled={busy || uncertain || stale} className="min-w-0">
            <FieldLegend className="sr-only">{replayLabels[action]}</FieldLegend>
            {preparing && (
              <div className="grid gap-1">
                <strong>{backup.backup_name || "Drive yedeği"}</strong>
                <p>Drive klasörü · {backup.drive_backup_id}</p>
                <p>İlk aktarım başlangıcı · {started ? new Date(started * 1000).toLocaleString("tr-TR") : "Bilinmiyor"}</p>
                <p>{backup.folders?.join(", ")} · {size(backup.bytes) || "Boyut bilinmiyor"}</p>
              </div>
            )}
            {creating && <ReplayCheck label="Farklı hedef kullan" checked={alternate} onChange={value => {
              setAlternate(value)
              setConfirmed(false)
            }} />}
            {creating && alternate && (
              <FieldGroup className="gap-3">
                <TextField label="Yeni hedef adresi" id="replay-host" value={destination.host} required maxLength={253}
                  autoCapitalize="none" spellCheck={false} onValueChange={value => changeTarget("host", value)} />
                <TextField label="Yeni kullanıcı adı" id="replay-user" value={destination.username} required maxLength={64}
                  autoCapitalize="none" spellCheck={false} onValueChange={value => changeTarget("username", value)} />
                <TextField label="SSH portu" id="replay-port" type="number" min={1} max={65535} required
                  value={destination.port} onValueChange={value => changeTarget("port", value)} />
              </FieldGroup>
            )}
            {alternate && <p>{creating ? "Yeni hedef" : "İlk hedef"} · {creating
              ? destination.username && destination.host ? target : "Adres ve kullanıcı adını girin." : original}</p>}
            {preparing && (
              <Alert role={undefined}><AlertDescription>
                Kaynağa bağlanılmaz. İlk hedefin arşiv anahtarı gerekir. {alternate
                  ? "İki hedef de doğrulanırsa arşiv iki kez indirilir. İki hesap da kısa süreli Drive erişimi alır."
                  : "İlk hedef kısa süreli Drive erişimi alır."} drive.file yetkisi bu yedekle sınırlı değildir.
                Seçilen hedef, özel dizinde açılan verilere erişebilir. Yayın için ayrıca onayınız istenir.
              </AlertDescription></Alert>
            )}
            {reviewing && <ReplayPreview record={record} />}
            {record.last_error && <Alert variant="destructive"><AlertDescription>{errorText(record.last_error)}</AlertDescription></Alert>}
            {reviewing && <p>{blocked ? "Engeli giderip planı yeniden kontrol edin."
              : "Yayın öncesi plan tekrar doğrulanır. Yeni posta veya farklı içerik varsa tüm yayın durur."}</p>}
            {action === "stop" && <p>Yapılan değişiklikler geri alınmaz. Durdurma doğrulandıktan sonra başka bir hedef için ilk kayıttan yeni deneme başlatabilirsiniz.</p>}
            {action === "reconnect" && <p>Mevcut denemenin sunucudaki durumu kontrol edilir.</p>}
            {action === "verify" && <p>Hedefteki sonuç yeniden doğrulanır. Yarım kalan yayın tekrarlanmaz.</p>}
            {action === "cleanup" && <p>Yalnızca bu denemenin geçici kopyaları kaldırılır. Drive yedeği korunur.</p>}
            {action === "close" && <p>{reviewText(record)} Bu deneme başarısız olarak kapatılacak. Değişiklikler geri alınmaz.</p>}
            {!blocked && (
              <>
                {!originalReady && (
                  <>
                    <p>{creating ? "İlk hedef için kayıtlı şifre bulunamadı." : "İlk hedef için geçerli bir şifre gerekiyor."}</p>
                    <TextField label="İlk hedef şifresi" type="password" autoComplete="off"
                      id="replay-original-password" name="original_password" required maxLength={4096} />
                  </>
                )}
                {alternate && !creating && record.target_ready && <ReplayCheck label="Yeni hedef şifresini yeniden gir" checked={replaceTarget} onChange={setReplaceTarget} />}
                {alternate && (creating || !record.target_ready || replaceTarget) && <TextField key={target} label="Yeni hedef şifresi" type="password" autoComplete="off"
                  id="replay-target-password" name="target_password" required maxLength={4096} />}
                {consent && <ReplayCheck label={consent} checked={confirmed} onChange={setConfirmed} />}
              </>
            )}
          </FieldSet>
        </form>
        <div className="grid gap-4">
          {error && <Alert variant="destructive"><AlertDescription>{error}</AlertDescription></Alert>}
          {stale && !busy && <Alert variant="destructive"><AlertDescription>Kayıt değişti. Geçmişten son durumu inceleyin.</AlertDescription></Alert>}
          <DialogFooter>
            <DialogClose render={<Button type="button" variant="outline" disabled={busy} />}>İptal</DialogClose>
            <Button type="submit" form="replay-form" disabled={disabled} variant={action === "close" ? "destructive" : "default"}
              data-agent-confirm={replaySubmit[action] + " · " + target}>
              {busy && <Spinner aria-hidden="true" data-icon="inline-start" />}{busy ? "Gönderiliyor…" : replaySubmit[action]}
            </Button>
          </DialogFooter>
        </div>
      </DialogContent>
    </Dialog>
  )
}
