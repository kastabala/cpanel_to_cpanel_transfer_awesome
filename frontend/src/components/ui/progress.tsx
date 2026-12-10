import {
  Progress as ProgressRoot,
  ProgressIndicator,
  ProgressTrack,
} from "@ui-sdk/react/progress"

// shadcn/ui UI SDK Progress, styled with the panel's existing colors.
export function Progress({ value, max, label }: { value: number; max: number; label: string }) {
  return (
    <ProgressRoot value={value} max={max} aria-label={label} data-slot="progress">
      <ProgressTrack className="relative h-1.5 w-full overflow-hidden rounded-full bg-accent" data-slot="progress-track">
        <ProgressIndicator className="h-full bg-primary" data-slot="progress-indicator" />
      </ProgressTrack>
    </ProgressRoot>
  )
}
