import { useCallback, useEffect, useRef, useState, type FormEvent } from "react"
import { ArrowRight } from "lucide-react"
import { api, ApiError, errorMessage } from "@/lib/api"
import { clearPasswords, ConnectionFields, input, populateHosts, readConnections, sides, type Hosts } from "@/components/panel-fields"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import { toast } from "@/components/ui/toast"
import { canResumePublication, errorText, labels, needsMonitor, pendingLabels, repeatAction, repeatFeedback, type RowAction, type Transfer } from "./model"
import { FilesDialog, ReplayDialog, TransferAlert, type RowDialog } from "./dialogs"
import { History } from "./history"

type Feedback = { text: string; error?: boolean }
type RowFeedback = Feedback & { stage?: string; stopPending?: boolean }

function unknownOutcome(error: unknown) {
  return !(error instanceof ApiError) || error.status >= 500
}

export function TransfersPage() {
  const form = useRef<HTMLFormElement>(null)
  const polling = useRef<Promise<void>>(null)
  const starting = useRef(false)
  const rowLocks = useRef(new Map<string, RowAction>())
  const previousStages = useRef<Map<string, string>>(null)
  const offline = useRef(false)
  const [records, setRecords] = useState<Transfer[]>([])
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [status, setStatus] = useState("Geçmiş yükleniyor…")
  const [message, setMessage] = useState<Feedback>()
  const [retry, setRetry] = useState<Transfer>()
  const [busy, setBusy] = useState(false)
  const [passwordVersion, setPasswordVersion] = useState(0)
  const [busyRecords, setBusyRecords] = useState<ReadonlyMap<string, RowAction>>(new Map())
  const [rowFeedback, setRowFeedback] = useState<Record<string, RowFeedback>>({})
  const [dialog, setDialog] = useState<RowDialog>()

  const refresh = useCallback(() => {
    if (polling.current) return polling.current
    const request = api<Transfer[]>("/api/jobs").then(jobs => {
      if (offline.current) toast.info("Panel bağlantısı geri geldi.")
      offline.current = false
      for (const job of jobs) {
        const previous = previousStages.current?.get(job.id)
        if (!previousStages.current || previous === job.stage) continue
        const description = [job.source_username, job.target_username].filter(Boolean).join(" → ")
        if (job.stage === "complete") toast.success("Aktarım tamamlandı.", { description })
        else if (job.stage === "stopped") toast.info("Aktarım durduruldu.", { description })
        else if (job.kind === "replay" && job.stage === "awaiting_approval") toast.info("Yayın planı incelemenizi bekliyor.", { description })
        else if (job.kind === "replay" && job.stage === "failed") toast.warning("Tekrar aktarım başarısız.", { description })
        else if (["failed", "blocked", "verification_required"].includes(job.stage)) {
          toast.warning(labels[job.stage], { description })
        }
      }
      previousStages.current = new Map(jobs.map(job => [job.id, job.stage]))
      setRecords(jobs)
      const attempts = jobs.filter(job => job.kind === "replay").length
      const count = attempts ? `${jobs.length - attempts} aktarım · ${attempts} tekrar denemesi.`
        : jobs.length ? jobs.length + " aktarım kayıtlı." : "Henüz aktarım yok."
      setStatus(count + " Otomatik güncelleniyor · Son güncelleme: " + new Date().toLocaleTimeString("tr-TR"))
    }).catch(error => {
      if (!offline.current) toast.warning("Canlı durum alınamıyor.", { description: "Aktarım sunucuda devam ediyor olabilir." })
      offline.current = true
      setStatus("Canlı bağlantı kesildi; tekrar deneniyor. Son görülen kayıtlar gösteriliyor. " + errorMessage(error))
    }).finally(() => {
      polling.current = null
      setLoading(false)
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
    function refreshWhenVisible() {
      if (document.visibilityState === "visible") refresh()
    }
    document.addEventListener("visibilitychange", refreshWhenVisible)
    window.addEventListener("online", refreshWhenVisible)
    return () => {
      window.clearInterval(timer)
      document.removeEventListener("visibilitychange", refreshWhenVisible)
      window.removeEventListener("online", refreshWhenVisible)
    }
  }, [refresh])

  async function refreshNow() {
    setRefreshing(true)
    try { await refresh() }
    finally { setRefreshing(false) }
  }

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

  async function runRowAction(record: Transfer, action: RowAction, work: () => Promise<string | void>) {
    if (rowLocks.current.has(record.id)) return
    rowLocks.current.set(record.id, action)
    setBusyRecords(new Map(rowLocks.current))
    if (action !== "status") setRowFeedback(current => ({ ...current, [record.id]: { text: "" } }))
    try {
      const text = await work()
      if (text) setRowFeedback(current => ({ ...current, [record.id]: { text, stage: record.stage, stopPending: action === "stop" } }))
    } catch (error) {
      const text = unknownOutcome(error)
        ? "İsteğin sonucu alınamadı. Tekrar denemeden önce güncel durumu kontrol edin."
        : errorText(errorMessage(error))
      setRowFeedback(current => ({ ...current, [record.id]: { text, error: true, stage: record.stage } }))
    }
    finally {
      if (action !== "status") await refreshAfterChange()
      rowLocks.current.delete(record.id)
      setBusyRecords(new Map(rowLocks.current))
    }
  }

  function repeat(record: Transfer) {
    const action = repeatAction(record)
    return runRowAction(record, action, async () => {
      await api(`/api/jobs/${record.id}/${action}`, "POST")
      return repeatFeedback[action]
    })
  }

  function closeDialog(removed = false, replayId?: string) {
    const trigger = dialog?.trigger
    setDialog(undefined)
    requestAnimationFrame(() => {
      const row = replayId && document.getElementById("job-" + replayId)
      if (row) row.focus()
      else if (!removed && trigger?.isConnected && !trigger.disabled) trigger.focus()
      else document.getElementById("refresh-history")?.focus()
    })
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (starting.current || (retry && rowLocks.current.has(retry.id))) return
    starting.current = true
    setBusy(true)
    if (retry) {
      rowLocks.current.set(retry.id, repeatAction(retry))
      setBusyRecords(new Map(rowLocks.current))
      setRowFeedback(current => ({ ...current, [retry.id]: { text: "" } }))
    }
    const node = event.currentTarget
    const body = readConnections(node, true)
    let requestSent = false
    try {
      if (retry) {
        const action = repeatAction(retry)
        requestSent = true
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
      setMessage({ error: true, text: requestSent && unknownOutcome(error)
        ? "İsteğin sonucu alınamadı. Tekrar denemeden önce listedeki güncel durumu kontrol edin."
        : detail })
      await refreshAfterChange()
    } finally {
      if (retry) {
        rowLocks.current.delete(retry.id)
        setBusyRecords(new Map(rowLocks.current))
      }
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
              {busy ? pendingLabels[retry ? repeatAction(retry) : "start"] : startLabel}
              {!busy && <ArrowRight aria-hidden="true" data-icon="inline-end" />}
            </Button>
          </div>
        </div>
        <div id="form-status" role="status" className={message ? undefined : "sr-only"}>
          {message && <Alert role={undefined} variant={message.error ? "destructive" : "default"}><AlertDescription>{message.text}</AlertDescription></Alert>}
        </div>
      </form>
      <History records={records} loading={loading} status={status} refreshing={refreshing} busyRecords={busyRecords} rowFeedback={rowFeedback}
        onRefresh={refreshNow}
        onRowRefresh={record => runRowAction(record, "status", refresh)}
        onFiles={(record, trigger, pointer) => setDialog({ type: "files", record, trigger, pointer })}
        onDelete={(record, trigger, pointer) => setDialog({ type: "delete", record, trigger, pointer })}
        onReplay={(record, action, trigger, pointer) => setDialog({ type: "replay", action, record, trigger, pointer })}
        onRepeat={(record, trigger, pointer) => {
          if (!record.resume_ready) prepareRetry(record)
          else if (canResumePublication(record)) setDialog({ type: "resume", record, trigger, pointer })
          else repeat(record)
        }}
        onUpdate={prepareRetry}
        onStop={record => runRowAction(record, "stop", async () => {
          await api(`/api/jobs/${record.id}/stop-active`, "POST", {})
          return "Durdurma isteği gönderildi. Sunucu sonucu bekleniyor."
        })}
        onCleanup={record => runRowAction(record, "cleanup", async () => {
          const result = await api<{ cleaned: boolean }>(`/api/jobs/${record.id}/cleanup`, "POST")
          return result.cleaned ? "Geçici kopyalar temizlendi." : "Geçici kopyalar korunuyor. Drive yedeğini ve hedef bağlantısını kontrol edin."
        })}
      />
      {dialog?.type === "files" && <FilesDialog dialog={dialog} onClose={closeDialog} />}
      {dialog?.type === "replay" && <ReplayDialog dialog={dialog} onClose={id => closeDialog(false, id)}
        current={records.find(row => row.id === dialog.record.id)}
        origin={records.find(row => row.id === dialog.record.origin_job_id)}
        refresh={refreshAfterChange} />}
      {dialog && (dialog.type === "delete" || dialog.type === "resume") && (
        <TransferAlert dialog={dialog} onClose={closeDialog} onResume={() => repeat(dialog.record)} onDeleted={() => {
          setRecords(jobs => jobs.filter(job => job.id !== dialog.record.id))
          if (retry?.id === dialog.record.id) newTransfer()
          toast.success("Aktarım kaydı silindi.")
          refreshAfterChange()
        }} />
      )}
    </>
  )
}
