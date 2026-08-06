import type { ReactNode } from 'react'

import styles from './KeyValueList.module.css'

export type KeyValueItem = {
  key: string
  label: ReactNode
  value: ReactNode
  /** Render value in the mono font — useful for IDs, timestamps, sizes. */
  mono?: boolean
}

type Props = {
  items: KeyValueItem[]
}

export function KeyValueList({ items }: Props) {
  return (
    <dl className={styles.kvList}>
      {items.map((item) => (
        <div key={item.key} className={styles.kvList__row}>
          <dt className={styles.kvList__label}>{item.label}</dt>
          <dd
            className={
              item.mono
                ? `${styles.kvList__value} ${styles['kvList__value--mono']}`
                : styles.kvList__value
            }
          >
            {item.value}
          </dd>
        </div>
      ))}
    </dl>
  )
}
