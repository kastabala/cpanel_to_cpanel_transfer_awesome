import { useEffect, useRef, useState, type FormEvent } from "react"
import { api, errorMessage } from "@/lib/api"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from "@/components/ui/alert-dialog"
import { Button } from "@/components/ui/button"
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Spinner } from "@/components/ui/spinner"
import { input, sideLabels, sides, TextField } from "@/components/panel-fields"
import { size, type Transfer } from "./model"

export type RowDialog = {
  type: "files" | "delete" | "resume"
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
          <DialogTitle>{["complete", "files_complete", "verification_required"].includes(record.stage) ? "Hedefte doğrulanan dosyalar" : "Kaynak dosya listesi"}</DialogTitle>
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
          <AlertDialogTitle>{deleting ? "Aktarımı sil" : "Yedekten devam et"}</AlertDialogTitle>
          <AlertDialogDescription id={deleting ? "delete-description" : undefined} className="break-text">
            {deleting ? (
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
            <AlertDialogAction type="submit" variant={deleting ? "destructive" : "default"} disabled={busy}>
              {busy && <Spinner aria-hidden="true" data-icon="inline-start" />}{busy ? "Siliniyor…" : deleting ? "Sil" : "Devam et"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </form>
      </AlertDialogContent>
    </AlertDialog>
  )
}
