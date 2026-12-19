"use client"

import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"

export interface Option {
  value: string
  label: string
}

/** A select over a short list of options. */
export function SimpleSelect(props: {
  value: string
  onChange: (value: string) => void
  options: Option[]
  className?: string
  disabled?: boolean
  label?: string
}) {
  return (
    <Select
      value={props.value}
      onValueChange={(value) => value !== null && props.onChange(value)}
      items={props.options}
      disabled={props.disabled}
    >
      <SelectTrigger className={props.className} aria-label={props.label}>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {props.options.map((option) => (
          <SelectItem key={option.value} value={option.value}>
            {option.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}
