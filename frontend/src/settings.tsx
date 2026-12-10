import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react"
import { Cloud, Folder, Link2, Play, ShieldCheck, Upload, type LucideIcon } from "lucide-react"
import { api, errorMessage } from "@/lib/api"
import { clearPasswords, ConnectionFields, input, populateHosts, readConnections, sides, sideLabels, TextField, type Hosts } from "@/components/panel-fields"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button, buttonVariants } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Checkbox } from "@/components/ui/checkbox"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { FieldLabel, FieldLegend, FieldSet } from "@/components/ui/field"
import { Spinner } from "@/components/ui/spinner"
import type { Transfer } from "./transfers/model"

const folders = ["public_html", "etc", "mail"] as const
type Scope = (typeof folders)[number]
type Operation = "prepare" | "start" | "status" | "stop" | "publication-plan" | "publish" | "verify-mail"
type JobResult = { id: string }
type Probe = {
  status: string
  message: string
  home?: string
  rsync_version?: string
  tools?: Record<string, boolean>
  folders?: Record<string, { directory: boolean; readable: boolean; writable: boolean }>
  capacity?: { physical_free_bytes: number; quota?: { byte_limit: number; bytes_used: number } }
  email?: { status: string; mailbox_count: number | null }
  outbound?: { connected: boolean; address?: string }[]
}
type ConnectionResult = Record<typeof sides[number], Probe> & { direct_connection: string; direction?: string; reason?: string }

function Section({ icon: Icon, title, children }: { icon: LucideIcon; title: string; children: ReactNode }) {
  return (
    <Card>
      <CardHeader><CardTitle><h2 className="flex items-center gap-2.5"><Icon className="size-5 text-muted-foreground" aria-hidden="true" />{title}</h2></CardTitle></CardHeader>
      <CardContent className="flex min-w-0 flex-col items-start gap-3">{children}</CardContent>
    </Card>
  )
}

function Status({ children, error, id }: { children: ReactNode; error?: boolean; id?: string }) {
  return <p id={id} role="status" className={error ? "break-text text-sm text-destructive" : "break-text text-sm text-muted-foreground"}>{children}</p>
}

export function SettingsPage() {
  const form = useRef<HTMLFormElement>(null)
  const jobId = useRef<HTMLInputElement>(null)
  const activePoll = useRef<number>(undefined)
  const polling = useRef(false)
  const pollGeneration = useRef(0)
  const activeOperation = useRef<Operation>(null)
  const testingRef = useRef(false)
  const savingRef = useRef(false)
  const [scope, setScope] = useState<Scope[]>([...folders])
  const [passwordVersion, setPasswordVersion] = useState(0)
  const [saved, setSaved] = useState("")
  const [saving, setSaving] = useState(false)
  const [testing, setTesting] = useState(false)
  const [status, setStatus] = useState("Henüz test yapılmadı.")
  const [probe, setProbe] = useState<ConnectionResult>()
  const [probeError, setProbeError] = useState(false)
  const [operation, setOperation] = useState<Operation>()
  const [jobStatus, setJobStatus] = useState("Henüz aktarım hazırlanmadı.")
  const [jobError, setJobError] = useState(false)
  const [details, setDetails] = useState<unknown>()

  function stopPolling() {
    window.clearInterval(activePoll.current)
    activePoll.current = undefined
    pollGeneration.current++
  }

  useEffect(() => {
    let current = true
    api<Hosts>("/api/hosts").then(hosts => {
      if (current && form.current) populateHosts(form.current, hosts)
    }).catch(() => { if (current) setSaved("Kayıtlı adresler okunamadı.") })
    api<Transfer[]>("/api/jobs").then(jobs => {
      const job = jobs[0]
      if (!current || !job || !jobId.current || jobId.current.value) return
      jobId.current.value = job.id
      const proof = job.mail_verification
      if (proof?.matching) {
        setDetails(proof)
        setJobStatus(`Aktarım doğrulandı · ${proof.target?.messages} posta mesajı eşleşiyor. Güncel durumu hesap bilgileriyle tekrar sorgulayabilirsiniz.` +
          (proof.quota_exceeded ? " Posta kotası aşılmış; yeni mesaj alımı için kota düzeltilmeli." : ""))
      } else setJobStatus("Kayıtlı aktarım bulundu. Hesap bilgilerini girerek sunucudaki durumunu tekrar alabilirsiniz.")
    }).catch(() => {})
    return () => { current = false; stopPolling() }
  }, [])

  function resetPasswords() {
    if (form.current) clearPasswords(form.current)
    setPasswordVersion(version => version + 1)
  }

  async function save(clear = false) {
    if (!form.current || savingRef.current) return
    const node = form.current
    savingRef.current = true
    setSaving(true)
    try {
      const hosts = Object.fromEntries(sides.map(side => [side, clear ? "" : input(node, side + ".host").value.trim()]))
      await api("/api/hosts", "PUT", hosts)
      if (clear) for (const side of sides) input(node, side + ".host").value = ""
      setSaved(clear ? "Kayıtlı adresler temizlendi." : "Yalnızca sunucu adresleri kaydedildi.")
    } catch (error) { setSaved(errorMessage(error)) }
    finally { savingRef.current = false; setSaving(false) }
  }

  async function testConnections(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (testingRef.current) return
    testingRef.current = true
    setTesting(true)
    setProbe(undefined)
    setProbeError(false)
    setStatus("SSH, rsync, kota ve iki yöndeki dış bağlantı kontrol ediliyor…")
    try {
      setProbe(await api<ConnectionResult>("/api/connections", "POST", readConnections(event.currentTarget)))
      setStatus("Bağlantı testi tamamlandı. Aktarım için ayrıca ön kontrol gerekir.")
    } catch (error) {
      setProbeError(true)
      setStatus(errorMessage(error))
    } finally {
      resetPasswords()
      testingRef.current = false
      setTesting(false)
    }
  }

  async function getStatus(id: string) {
    if (!form.current || polling.current) return
    polling.current = true
    const generation = pollGeneration.current
    try {
      const value = await api<{ source: { stage: string }; target: { stage: string } }>(`/api/jobs/${id}/status`, "POST", readConnections(form.current))
      if (generation !== pollGeneration.current) return
      setDetails(value)
      setJobError(false)
      setJobStatus(value.target.stage === "complete"
        ? "Dosya özetleri ve cPanel posta hesapları doğrulandı. Posta kutusuna giriş ve yeni mesaj teslimi ayrıca doğrulanmalı."
        : value.target.stage === "staged_verified" ? "Arşiv hedefte doğrulandı; güvenli yayınlama hazırlanıyor."
        : "Sunucudaki güncel durum alındı.")
      if (["complete", "publication_blocked", "blocked"].includes(value.target.stage) || value.source.stage === "blocked") stopPolling()
    } catch (error) {
      if (generation === pollGeneration.current) {
        setJobError(true)
        setJobStatus(errorMessage(error))
        stopPolling()
      }
    } finally { polling.current = false }
  }

  function startPolling(id: string) {
    stopPolling()
    activePoll.current = window.setInterval(() => {
      if (!activeOperation.current && jobId.current?.value === id) getStatus(id)
    }, 5000)
  }

  async function run(action: Operation) {
    if (!form.current || !jobId.current || activeOperation.current) return
    const formNode = form.current
    const idField = jobId.current
    let id = idField.value.trim()
    if (!id && action !== "prepare" && action !== "start") {
      setJobError(true)
      setJobStatus("Aktarım kimliğini girin.")
      idField.focus()
      return
    }
    if (!formNode.reportValidity()) return
    activeOperation.current = action
    setOperation(action)
    setJobError(false)
    try {
      if (action === "status") {
        await getStatus(id)
        return
      }
      const connections = readConnections(formNode)
      if (action === "prepare" || (action === "start" && !id)) {
        setJobStatus("İki hesapta kota ve erişim doğrulanıyor; ayrı aktarım alanı hazırlanıyor…")
        const value = await api<JobResult>("/api/jobs/prepare", "POST", { ...connections, folders: scope })
        idField.value = id = value.id
        if (action === "prepare") {
          setDetails(value)
          setJobStatus("Hazır. Şifreli arşivi göndermek için aktarımı başlatın.")
          return
        }
      }
      const result = await api<{ matching?: boolean; conflict_count?: number }>(`/api/jobs/${id}/${action}`, "POST", connections)
      switch (action) {
        case "start":
          setJobStatus("Sunucudaki bağımsız aktarım başladı.")
          startPolling(id)
          await getStatus(id)
          break
        case "stop":
          stopPolling()
          setJobStatus("Durdurma isteği iki sunucuya iletildi. Durumu tekrar alarak doğrulayın.")
          break
        case "publication-plan":
          setDetails(result)
          setJobStatus(result.conflict_count ? "Çakışmalar var; mevcut dosyalara yazılmadı." : "Mevcut dosyalarla çakışma yok.")
          break
        case "publish":
          setJobStatus("Hedefte yayınlama ve doğrulama başladı.")
          startPolling(id)
          break
        case "verify-mail":
          setDetails(result)
          setJobStatus(result.matching ? "Posta klasörleri, mesaj sayıları ve boyutları eşleşiyor. Şifreyle giriş ve yeni mesaj teslimi ayrıca sınanmalı." : "Posta sayıları farklı; ayrıntıları kontrol edin.")
      }
    } catch (error) {
      setJobError(true)
      setJobStatus(errorMessage(error))
    } finally {
      activeOperation.current = null
      setOperation(undefined)
    }
  }

  function jobButton(action: Operation, label: string, variant: "default" | "outline" | "destructive" = "outline") {
    return (
      <Button type="button" size="lg" variant={variant} disabled={Boolean(operation) || testing} onClick={() => run(action)}>
        {operation === action && <Spinner aria-hidden="true" data-icon="inline-start" />}{label}
      </Button>
    )
  }

  return (
    <>
      <h1>Teknik ayarlar</h1>
      <form id="connections" ref={form} autoComplete="off" className="grid gap-5" onSubmit={testConnections}>
        <ConnectionFields advanced passwordVersion={passwordVersion} />
        <Card>
          <CardContent>
            <FieldSet>
              <FieldLegend><span className="flex items-center gap-2.5"><Folder className="size-5 text-muted-foreground" aria-hidden="true" />Aktarım kapsamı</span></FieldLegend>
              <div className="flex flex-wrap gap-x-5 gap-y-2">
                {folders.map(folder => (
                  <FieldLabel key={folder} className="scope-option">
                    <Checkbox checked={scope.includes(folder)} onCheckedChange={checked => setScope(current =>
                      folders.filter(item => item === folder ? checked : current.includes(item)),
                    )} /> <code>{folder}</code>
                  </FieldLabel>
                ))}
              </div>
              <p className="text-sm text-muted-foreground">Hedefteki mevcut veriler korunur. MySQL, WHM, root ve DNS işlemleri kapsam dışıdır.</p>
            </FieldSet>
          </CardContent>
        </Card>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap gap-2">
            <Button type="button" size="lg" variant="outline" disabled={saving} onClick={() => save()}>Adresleri kaydet</Button>
            <Button type="button" size="lg" variant="outline" disabled={saving} onClick={() => save(true)}>Kayıtlı adresleri temizle</Button>
          </div>
          <Button type="submit" size="lg" disabled={testing || Boolean(operation)}>
            {testing ? <Spinner aria-hidden="true" data-icon="inline-start" /> : <Play aria-hidden="true" data-icon="inline-start" />}
            {testing ? "Bağlantılar test ediliyor…" : "Bağlantıları test et"}
          </Button>
        </div>
        {saved && <Status>{saved}</Status>}
      </form>
      <Section icon={Link2} title="Bağlantı sonuçları">
        <Status error={probeError}>{status}</Status>
        {probe && <ConnectionResults data={probe} />}
      </Section>
      <DriveSection form={form} jobId={jobId} resetPasswords={resetPasswords} />
      <Section icon={Play} title="Pilot aktarım">
        <p className="text-sm text-muted-foreground">Aktarım hedefte doğrulanır. Çakışma kontrolünden geçen dosyalar seçilen klasörlere yerleştirilir.</p>
        <div className="w-full sm:max-w-sm">
          <TextField label="Aktarım kimliği" id="job-id" ref={jobId} maxLength={24} autoComplete="off" spellCheck={false}
            disabled={Boolean(operation)} onChange={stopPolling} />
        </div>
        <div className="flex flex-wrap gap-2">
          {jobButton("prepare", "Yalnızca ön kontrol yap")}
          {jobButton("start", "Aktarımı başlat", "default")}
          {jobButton("status", "Durumu tekrar al")}
          {jobButton("stop", "Durdur", "destructive")}
        </div>
        <Status id="job-status" error={jobError}>{jobStatus}</Status>
        {details !== undefined && <pre className="job-details">{JSON.stringify(details, null, 2)}</pre>}
      </Section>
      <Section icon={Upload} title="Hedefe yayınlama">
        <p className="text-sm text-muted-foreground">Çakışma kontrolü farklı içeriğe sahip hedef dosyalarını korur. Posta hesapları hedef cPanel kullanıcı kimliğiyle oluşturulur.</p>
        <div className="flex flex-wrap gap-2">
          {jobButton("publication-plan", "Çakışmaları ve posta hesaplarını kontrol et")}
          {jobButton("publish", "Doğrulanan dosyaları hedefe yayınla")}
          {jobButton("verify-mail", "Posta klasörlerini ve mesaj sayılarını doğrula")}
        </div>
      </Section>
      <Alert>
        <ShieldCheck aria-hidden="true" />
        <AlertTitle>Güvenli aktarım</AlertTitle>
        <AlertDescription>
          Arşiv kaynakta şifrelenir ve Google Drive üzerinden hedefte doğrulanır. Dosyalar panelin çalıştığı cihazdan geçmez.
          SSH sunucu kimliği güvenilen anahtar kayıtlarıyla doğrulanır.
        </AlertDescription>
      </Alert>
    </>
  )
}

type DriveState = { connected: boolean; folder?: { name: string } }
type DriveAction = "client" | "folder" | "restore"

function DriveSection({ form, jobId, resetPasswords }: {
  form: React.RefObject<HTMLFormElement | null>
  jobId: React.RefObject<HTMLInputElement | null>
  resetPasswords: () => void
}) {
  const inFlight = useRef(false)
  const [state, setState] = useState<DriveState>()
  const [message, setMessage] = useState("")
  const [error, setError] = useState(false)
  const [authUrl, setAuthUrl] = useState("")
  const [busy, setBusy] = useState<DriveAction>()

  function load() {
    return api<DriveState>("/api/drive/status").then(setState)
  }

  useEffect(() => {
    load().catch(error => { setError(true); setMessage(errorMessage(error)) })
  }, [])

  async function run(action: DriveAction, task: () => Promise<void>) {
    if (inFlight.current) return
    inFlight.current = true
    setBusy(action)
    setError(false)
    setMessage("")
    try { await task() }
    catch (error) { setError(true); setMessage(errorMessage(error)) }
    finally { setBusy(undefined); inFlight.current = false }
  }

  function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = event.currentTarget
    run("client", async () => {
      const secret = input(fields, "client_secret")
      try {
        const value = await api<{ url: string }>("/api/drive/client", "POST", {
          client_id: input(fields, "client_id").value, client_secret: secret.value,
        })
        setAuthUrl(value.url)
        setMessage("Google ile bağlan bağlantısından sınırlı erişimi tamamlayın.")
      } finally { secret.value = "" }
    })
  }

  function restore() {
    const id = jobId.current?.value.trim()
    if (!id) {
      setError(true)
      setMessage("Kayıtlı aktarımın kimliğini girin.")
      jobId.current?.focus()
      return
    }
    if (!form.current?.reportValidity()) return
    const connections = readConnections(form.current)
    run("restore", async () => {
      try {
        await api(`/api/jobs/${id}/restore-drive`, "POST", connections)
        await load()
      } finally { resetPasswords() }
    })
  }

  const connectionStatus = state?.connected ? "Google Drive bağlı" + (state.folder ? " · " + state.folder.name : "")
    : state ? "Google Drive henüz bağlı değil." : "Google bağlantısı kontrol ediliyor."
  return (
    <Section icon={Cloud} title="Google Drive bağlantısı">
      <p className="text-sm text-muted-foreground">Google bağlantısı yalnızca uygulamanın oluşturduğu dosyalara erişir.</p>
      <Status id="drive-status" error={error}>{message || connectionStatus}</Status>
      <Collapsible className="max-w-full">
        <CollapsibleTrigger render={<Button type="button" variant="outline" size="lg" />}>Google bağlantısını kur</CollapsibleTrigger>
        <CollapsibleContent keepMounted>
          <form className="grid gap-3 pt-4 sm:w-sm" autoComplete="off" onSubmit={prepare}>
            <TextField label="OAuth istemci kimliği" id="client-id" name="client_id" required autoComplete="off" spellCheck={false} />
            <TextField label="OAuth istemci sırrı" id="client-secret" name="client_secret" required type="password" autoComplete="off" />
            <Button type="submit" className="justify-self-start" disabled={Boolean(busy)}>
              {busy === "client" && <Spinner aria-hidden="true" data-icon="inline-start" />} Google bağlantısını hazırla
            </Button>
          </form>
        </CollapsibleContent>
      </Collapsible>
      <div className="flex flex-wrap gap-2">
        {authUrl && <a href={authUrl} className={buttonVariants({size: "lg"})}>Google ile bağlan</a>}
        {state?.connected && !state.folder &&
          <Button type="button" variant="outline" size="lg" disabled={Boolean(busy)} onClick={() => run("folder", async () => {
            await api("/api/drive/folder", "POST", {})
            await load()
          })}>
            {busy === "folder" && <Spinner aria-hidden="true" data-icon="inline-start" />}Aktarım alt klasörünü oluştur
          </Button>}
        <Button type="button" variant="outline" size="lg" disabled={Boolean(busy)} onClick={restore}>
          {busy === "restore" && <Spinner aria-hidden="true" data-icon="inline-start" />}Kayıtlı aktarımın yedek bağlantısını geri al
        </Button>
      </div>
    </Section>
  )
}

function gib(bytes: number) {
  return (bytes / 1024 ** 3).toFixed(2) + " GiB"
}

function ConnectionResults({ data }: { data: ConnectionResult }) {
  return (
    <div className="grid w-full min-w-0 gap-3 break-text">
      <div className="grid gap-3 md:grid-cols-2">
        {sides.map(side => {
          const result = data[side]
          const quota = result.capacity?.quota
          return (
            <div key={side} className="grid min-w-0 gap-1.5 rounded-lg border bg-muted/30 p-3 text-sm">
              <h3 className="flex flex-wrap items-center gap-2 font-semibold">
                {sideLabels[side]} sunucu · SSH <Badge data-tone={result.status === "PASS" ? "success" : "warning"}>{result.status}</Badge>
              </h3>
              <p>{result.message}</p>
              {result.home && <p>Hesap home: {result.home}</p>}
              {result.rsync_version && <p>{result.rsync_version}</p>}
              {Object.entries(result.tools || {}).map(([name, ready]) => <p key={name}>{name}: {ready ? "PASS" : "BLOCKED"}</p>)}
              {Object.entries(result.folders || {}).map(([name, folder]) => <p key={name}>{name}: {folder.directory && folder.readable ? "okunabilir dizin" : "BLOCKED"} · Yazma yetkisi: {folder.writable ? "var" : "yok"}</p>)}
              {result.capacity && <p>Fiziksel boş disk: {gib(result.capacity.physical_free_bytes)}</p>}
              {quota && quota.byte_limit > 0 ? <p>Hesapta kalan kota: {gib(Number(quota.byte_limit) - Number(quota.bytes_used))}</p>
                : result.capacity && <p>Hesap kota sınırı doğrulanamadı.</p>}
              {result.email && <p>cPanel posta hesapları: {result.email.status}{result.email.mailbox_count !== null && ` · ${result.email.mailbox_count} hesap`} · Mesajlar ve giriş doğrulanmadı.</p>}
              {result.outbound?.map((item, index) => <p key={index}>Diğer sunucuya SSH: {item.connected ? "PASS" : "BLOCKED"}{item.address && " · " + item.address}</p>)}
            </div>
          )
        })}
      </div>
      <p>Doğrudan bağlantı: {data.direct_connection}{data.direction && (data.direction === "source_push" ? " · Kaynak hedefe gönderir" : " · Hedef kaynaktan çeker")}</p>
      {data.reason && <p>{data.reason}</p>}
    </div>
  )
}
