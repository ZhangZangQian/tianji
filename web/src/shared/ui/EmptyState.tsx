import type { ReactNode } from 'react'

import styles from './EmptyState.module.css'

type Props = {
  title: string
  description?: string
  icon?: ReactNode
  action?: ReactNode
}

export function EmptyState({ title, description, icon, action }: Props) {
  return (
    <div className={styles.emptyState}>
      {icon && <div className={styles.emptyState__icon}>{icon}</div>}
      <h2 className={styles.emptyState__title}>{title}</h2>
      {description && <p className={styles.emptyState__description}>{description}</p>}
      {action && <div className={styles.emptyState__action}>{action}</div>}
    </div>
  )
}
