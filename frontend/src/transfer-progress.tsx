import { createRoot, type Root } from "react-dom/client"
import { Progress } from "@/components/ui/progress"
import "./index.css"

class TransferProgress extends HTMLElement {
  private root?: Root
  private fallback?: HTMLProgressElement

  connectedCallback() {
    const fallback = this.querySelector("progress")
    if (!fallback) return
    this.fallback = fallback
    this.root = createRoot(this)
    this.root.render(
      <Progress value={fallback.value} max={fallback.max}
        label={fallback.getAttribute("aria-label") || "Aşama ilerlemesi"} />,
    )
  }

  disconnectedCallback() {
    this.root?.unmount()
    if (this.fallback && !this.fallback.parentNode) this.append(this.fallback)
  }
}

customElements.define("transfer-progress", TransferProgress)
