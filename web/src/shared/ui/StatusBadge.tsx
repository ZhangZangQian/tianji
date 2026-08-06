import type { ReactNode } from 'react'

import styles from './StatusBadge.module.css'

export type StatusKind = 'success' | 'warning' | 'error' | 'info' | 'neutral' | 'running'

type Props = {
  kind: StatusKind
  children: ReactNode
}

const kindToClass: Record<StatusKind, string> = {
  success: styles['statusBadge--success'],
  warning: styles['statusBadge--warning'],
  error: styles['statusBadge--error'],
  info: styles['statusBadge--info'],
  neutral: styles['statusBadge--neutral'],
  running: styles['statusBadge--running'],
}

export function StatusBadge({ kind, children }: Props) {
  return (
    <span role="status" className={`${styles.statusBadge} ${kindToClass[kind]}`}>
      {children}
    </span>
  )
}
