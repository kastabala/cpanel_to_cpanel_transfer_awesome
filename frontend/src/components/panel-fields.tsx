import { useState, type ComponentProps } from "react"
import { ChevronDown, Eye, EyeOff, Server } from "lucide-react"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"

export const sides = ["source", "target"] as const
export const sideLabels = { source: "Kaynak", target: "Hedef" }

export type Hosts = Record<typeof sides[number], string>

export function input(form: HTMLFormElement, name: string) {
  return form.elements.namedItem(name) as HTMLInputElement
}

export function readConnections(form: HTMLFormElement, trim = false) {
  function read(side: typeof sides[number]) {
    const host = input(form, side + ".host").value
    const username = input(form, side + ".username").value
    return {
      host: trim ? host.trim() : host,
      username: trim ? username.trim() : username,
      password: input(form, side + ".password").value,
      port: Number(input(form, side + ".port").value),
    }
  }
  return { source: read("source"), target: read("target") }
}

export function clearPasswords(form: HTMLFormElement) {
  for (const side of sides) input(form, side + ".password").value = ""
}

export function populateHosts(form: HTMLFormElement, hosts: Hosts) {
  for (const side of sides) {
    const field = input(form, side + ".host")
    if (!field.value) field.value = hosts[side] || ""
  }
}

export function TextField({ label, id, ...props }: ComponentProps<typeof Input> & { label: string; id: string }) {
  return <Field><FieldLabel htmlFor={id}>{label}</FieldLabel><Input id={id} {...props} /></Field>
}

function PasswordField({ label, id, name }: { label: string; id: string; name: string }) {
  const [visible, setVisible] = useState(false)
  return (
    <Field>
      <FieldLabel htmlFor={id}>{label}</FieldLabel>
      <div className="relative min-w-0">
        <Input id={id} name={name} type={visible ? "text" : "password"} autoComplete="off" maxLength={4096} required className="pr-11" />
        <Button type="button" variant="ghost" size="icon" className="absolute inset-e-0 top-1/2 -translate-y-1/2"
          aria-label={label + (visible ? " gizle" : " göster")} aria-controls={id} onClick={() => setVisible(!visible)}>
          {visible ? <EyeOff aria-hidden="true" /> : <Eye aria-hidden="true" />}
        </Button>
      </div>
    </Field>
  )
}

export function ConnectionFields({ advanced = false, disabled = false, passwordVersion = 0 }: {
  advanced?: boolean
  disabled?: boolean
  passwordVersion?: number
}) {
  return (
    <div className="grid gap-5 md:grid-cols-2">
      {sides.map(side => {
        const label = sideLabels[side]
        const clearSide = (form: HTMLFormElement | null) => {
          if (form && !advanced) input(form, side + ".password").value = ""
        }
        return (
          <Card key={side} className="min-w-0">
            <CardHeader><CardTitle><h3 className="flex items-center gap-2.5">
              <Server aria-hidden="true" className="size-5 text-muted-foreground" /> {label} sunucu
            </h3></CardTitle></CardHeader>
            <CardContent>
              <fieldset className="min-w-0" disabled={disabled}>
                <legend className="sr-only">{label} sunucu</legend>
                <FieldGroup className={advanced ? "connection-fields connection-fields-inline" : "connection-fields"}>
                  <TextField label="Sunucu adresi" id={side + "-host"} name={side + ".host"}
                    placeholder={(side === "source" ? "kaynak" : "hedef") + ".example.com"}
                    required maxLength={253} autoCapitalize="none" spellCheck={false}
                    onInput={event => clearSide(event.currentTarget.form)} />
                  <TextField label="Kullanıcı adı" id={side + "-username"} name={side + ".username"}
                    required maxLength={advanced ? 128 : 64} autoComplete="off"
                    autoCapitalize="none" spellCheck={false} onInput={event => clearSide(event.currentTarget.form)} />
                  <PasswordField key={passwordVersion} label="Şifre" id={side + "-password"} name={side + ".password"} />
                  {advanced ? (
                    <Collapsible>
                      <CollapsibleTrigger render={<Button type="button" variant="secondary" className="group w-full justify-start" />}>
                        <ChevronDown aria-hidden="true" data-icon="inline-start" className="group-aria-expanded:rotate-180" />
                        SSH bağlantı noktası
                      </CollapsibleTrigger>
                      <CollapsibleContent keepMounted>
                        <div className="pt-3">
                          <TextField label="SSH portu" id={side + "-port"} name={side + ".port"} type="number"
                            min={1} max={65535} defaultValue="22" required
                            onInvalid={event => {
                              const form = event.currentTarget.form
                              if (form) openInvalidPort(form, event.currentTarget)
                            }} />
                        </div>
                      </CollapsibleContent>
                    </Collapsible>
                  ) : <input type="hidden" name={side + ".port"} defaultValue={22} />}
                </FieldGroup>
              </fieldset>
            </CardContent>
          </Card>
        )
      })}
    </div>
  )
}

function openInvalidPort(form: HTMLFormElement, port: HTMLInputElement) {
  const section = port.closest("[hidden]")
  const trigger = section?.id ? form.querySelector<HTMLButtonElement>(`[aria-controls="${section.id}"]`) : null
  if (trigger) {
    trigger.click()
    requestAnimationFrame(() => port.reportValidity())
  }
}
