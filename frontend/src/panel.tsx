import { createRoot } from "react-dom/client"
import { ArrowRightLeft, Settings } from "lucide-react"
import { buttonVariants } from "@/components/ui/button"
import { Toaster } from "@/components/ui/toast"
import { SettingsPage } from "./settings"
import { TransfersPage } from "./transfers/page"
import "./index.css"

const settings = document.body.dataset.page === "settings"

createRoot(document.getElementById("panel")!).render(
  <>
    <header className="border-b bg-card">
      <div className="panel-width flex min-h-14 flex-wrap items-center gap-x-7 gap-y-2 py-2">
        <a href="/" className="min-w-0 text-lg font-bold tracking-tight">cPanel Aktarım</a>
        <nav aria-label="Ana gezinme" className="flex flex-wrap gap-1">
          <a href="/" aria-current={settings ? undefined : "page"} className={buttonVariants({variant: "ghost", size: "lg"})}>
            <ArrowRightLeft aria-hidden="true" data-icon="inline-start" /> Aktarımlar
          </a>
          <a href="/settings" aria-current={settings ? "page" : undefined} className={buttonVariants({variant: "ghost", size: "lg"})}>
            <Settings aria-hidden="true" data-icon="inline-start" /> Teknik ayarlar
          </a>
        </nav>
      </div>
    </header>
    <main className="panel-width flex min-w-0 flex-col gap-6 py-6 sm:py-8">
      {settings ? <SettingsPage /> : <TransfersPage />}
    </main>
    <Toaster />
  </>,
)
