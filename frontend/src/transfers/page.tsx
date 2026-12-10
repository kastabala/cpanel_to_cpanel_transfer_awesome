import { useCallback, useEffect, useRef, useState, type FormEvent } from "react"
import { ArrowRight } from "lucide-react"
import { api, errorMessage } from "@/lib/api"
import { clearPasswords, ConnectionFields, input, populateHosts, readConnections, sides, type Hosts } from "@/components/panel-fields"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import { canResumePublication, errorText, needsMonitor, repeatAction, repeatFeedback, type Transfer } from "./model"
import { FilesDialog, TransferAlert, type RowDialog } from "./dialogs"
import { History } from "./history"

type Feedback = { text: string; error?: boolean }

export function TransfersPage() {
  const form = useRef<HTMLFormElement>(null)
  const polling = useRef<Promise<void>>(null)
  const starting = useRef(false)
  const rowLocks = useRef(new Set<string>())
  const [records, setRecords] = useState<Transfer[]>([])
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [status, setStatus] = useState("Geçmiş yükleniyor…")
  const [feedback, setFeedback] = useState("")
  const [message, setMessage] = useState<Feedback>()
  const [retry, setRetry] = useState<Transfer>()
  const [busy, setBusy] = useState(false)
  const [passwordVersion, setPasswordVersion] = useState(0)
  const [busyRecords, setBusyRecords] = useState<ReadonlySet<string>>(new Set())
  const [dialog, setDialog] = useState<RowDialog>()

  const refresh = useCallback(() => {
    if (polling.current) return polling.current
    setRefreshing(true)
    const request = api<Transfer[]>("/api/jobs").then(jobs => {
      setRecords(jobs)
      const count = jobs.length ? jobs.length + " aktarım kayıtlı." : "Henüz aktarım yok."
      setStatus(count + " Otomatik güncelleniyor · Son güncelleme: " + new Date().toLocaleTimeString("tr-TR"))
    }).catch(error => {
      setStatus("Canlı bağlantı kesildi; tekrar deneniyor. Son görülen kayıtlar gösteriliyor. " + errorMessage(error))
    }).finally(() => {
      polling.current = null
      setLoading(false)
      setRefreshing(false)
    })
    polling.current = request
    return request
  }, [])

  useEffect(() => {
    api<Hosts>("/api/hosts").then(hosts => {
      if (form.current) populateHosts(form.current, hosts)
    }).catch(() => {})
    refresh()
    const timer = window.setInterval(refresh, 5000)
    return () => window.clearInterval(timer)
  }, [refresh])

  function resetPasswords() {
    if (form.current) clearPasswords(form.current)
    setPasswordVersion(version => version + 1)
  }

  function prepareRetry(record: Transfer) {
    if (starting.current || !form.current) return
    const node = form.current
    resetPasswords()
    for (const side of sides) {
      input(node, side + ".host").value = record[`${side}_host`] || ""
      input(node, side + ".username").value = record[`${side}_username`] || ""
      input(node, side + ".port").value = String(record[`${side}_port`] || 22)
    }
    setRetry(record)
    setMessage({ text: needsMonitor(record) ? "Sunucudaki mevcut aktarımı izlemek için bağlantıyı bir kez doğrulayın."
      : canResumePublication(record) ? "Şifreleri girip onaylayın. Hedef tekrar kontrol edilir ve hazır yedekten devam edilir."
      : record.stage === "start_interrupted" ? "Mevcut aktarımı güvenli şekilde devam ettirmek için şifreleri girin."
      : "Aynı aktarımın bağlantı şifrelerini girin veya güncelleyin." })
    input(node, "source.host").focus()
  }

  async function refreshAfterChange() {
    if (polling.current) await polling.current
    await refresh()
  }

  async function runRowAction(record: Transfer, work: () => Promise<void>) {
    if (rowLocks.current.has(record.id)) return
    rowLocks.current.add(record.id)
    setBusyRecords(new Set(rowLocks.current))
    try { await work() }
    catch (error) { setFeedback(errorText(errorMessage(error))) }
    finally {
      await refreshAfterChange()
      rowLocks.current.delete(record.id)
      setBusyRecords(new Set(rowLocks.current))
    }
  }

  function repeat(record: Transfer) {
    return runRowAction(record, async () => {
      const action = repeatAction(record)
      await api(`/api/jobs/${record.id}/${action}`, "POST")
      setFeedback(repeatFeedback[action])
    })
  }

  function closeDialog(removed = false) {
    const trigger = dialog?.trigger
    setDialog(undefined)
    requestAnimationFrame(() => {
      if (!removed && trigger?.isConnected && !trigger.disabled) trigger.focus()
      else document.getElementById("refresh-history")?.focus()
    })
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (starting.current) return
    starting.current = true
    setBusy(true)
    const node = event.currentTarget
    const body = readConnections(node, true)
    let requestSent = false
    try {
      if (retry) {
        const action = repeatAction(retry)
        await api(`/api/jobs/${retry.id}/${action}`, "POST", body)
        setMessage({ text: repeatFeedback[action] })
      } else {
        setMessage({ text: "Başlatma isteği gönderiliyor. Kontroller bitince durum geçmişte güncellenecek." })
        await api("/api/hosts", "PUT", { source: body.source.host, target: body.target.host })
        requestSent = true
        const job = await api<{ id: string }>("/api/transfers", "POST", body)
        setMessage({ text: `Aktarım başladı · ${job.id}. İlerlemeyi geçmişten takip edebilirsiniz.` })
      }
      setRetry(undefined)
      input(node, "source.port").value = "22"
      input(node, "target.port").value = "22"
      await refreshAfterChange()
    } catch (error) {
      const detail = errorText(errorMessage(error))
      setMessage({ error: true, text: retry?.stage === "start_interrupted" ? detail
        : requestSent ? "Başlatma sonucu: " + detail + " Yeniden başlatmadan önce listedeki durumu kontrol edin."
        : "Aktarım başlamadı: " + detail })
      await refreshAfterChange()
    } finally {
      resetPasswords()
      setBusy(false)
      starting.current = false
    }
  }

  function newTransfer() {
    if (starting.current || !form.current) return
    for (const side of sides) input(form.current, side + ".port").value = "22"
    setRetry(undefined)
    resetPasswords()
    setMessage(undefined)
  }

  const startLabel = !retry ? "Aktarımı başlat" : needsMonitor(retry) ? "İzlemeyi bağla"
    : canResumePublication(retry) ? "Doğrula ve devam et" : retry.stage === "start_interrupted" ? "Başlatmayı tamamla" : "Aktarımı yeniden başlat"
  return (
    <>
      <h1>Aktarımlar</h1>
      <form id="transfer-form" ref={form} className="grid gap-4" autoComplete="off" aria-busy={busy} onSubmit={submit}>
        <h2>Yeni aktarım</h2>
        <ConnectionFields disabled={busy} passwordVersion={passwordVersion} />
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-sm text-muted-foreground"><code>public_html</code>, <code>etc</code> ve <code>mail</code> aktarılır. Şifreler bu cihazda şifreli saklanır.</p>
          <div className="flex flex-wrap gap-2">
            {retry && <Button id="new-transfer" type="button" variant="outline" disabled={busy} onClick={newTransfer}>Yeni aktarım</Button>}
            <Button id="start" type="submit" size="lg" disabled={busy}>
              {busy && <Spinner aria-hidden="true" data-icon="inline-start" />}
              {busy ? "Başlatılıyor…" : startLabel}
              {!busy && <ArrowRight aria-hidden="true" data-icon="inline-end" />}
            </Button>
          </div>
        </div>
        <div id="form-status" role="status" className={message ? undefined : "sr-only"}>
          {message && <Alert role={undefined} variant={message.error ? "destructive" : "default"}><AlertDescription>{message.text}</AlertDescription></Alert>}
        </div>
      </form>
      <History records={records} loading={loading} status={status} feedback={feedback} refreshing={refreshing} busyRecords={busyRecords}
        onRefresh={refresh}
        onFiles={(record, trigger, pointer) => setDialog({ type: "files", record, trigger, pointer })}
        onDelete={(record, trigger, pointer) => setDialog({ type: "delete", record, trigger, pointer })}
        onRepeat={(record, trigger, pointer) => {
          if (!record.resume_ready) prepareRetry(record)
          else if (canResumePublication(record)) setDialog({ type: "resume", record, trigger, pointer })
          else repeat(record)
        }}
        onUpdate={prepareRetry}
        onStop={record => runRowAction(record, async () => { await api(`/api/jobs/${record.id}/stop-active`, "POST", {}) })}
        onCleanup={record => runRowAction(record, async () => {
          const result = await api<{ cleaned: boolean }>(`/api/jobs/${record.id}/cleanup`, "POST")
          setFeedback(result.cleaned ? "Geçici kopyalar temizlendi." : "Geçici kopyalar korunuyor. Drive yedeğini ve hedef bağlantısını kontrol edin.")
        })}
      />
      {dialog?.type === "files" && <FilesDialog dialog={dialog} onClose={closeDialog} />}
      {dialog && dialog.type !== "files" && (
        <TransferAlert dialog={dialog} onClose={closeDialog} onResume={() => repeat(dialog.record)} onDeleted={() => {
          setRecords(jobs => jobs.filter(job => job.id !== dialog.record.id))
          if (retry?.id === dialog.record.id) newTransfer()
          setFeedback("Aktarım kaydı silindi.")
          refreshAfterChange()
        }} />
      )}
    </>
  )
}
