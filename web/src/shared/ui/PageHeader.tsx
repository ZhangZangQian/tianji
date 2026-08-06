import type { ReactNode } from 'react'

import styles from './PageHeader.module.css'

type Props = {
  title: string
  id?: string
  subtitle?: string
  actions?: ReactNode
  breadcrumb?: ReactNode
}

export function PageHeader({ title, id, subtitle, actions, breadcrumb }: Props) {
  return (
    <header className={styles.pageHeader}>
      {breadcrumb && <div className={styles.pageHeader__breadcrumb}>{breadcrumb}</div>}
      <div className={styles.pageHeader__row}>
        <div className={styles.pageHeader__text}>
          <h1 id={id} className={styles.pageHeader__title}>{title}</h1>
          {subtitle && <p className={styles.pageHeader__subtitle}>{subtitle}</p>}
        </div>
        {actions && <div className={styles.pageHeader__actions}>{actions}</div>}
      </div>
    </header>
  )
}
