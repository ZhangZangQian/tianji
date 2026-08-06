import { Button } from 'antd'
import type { Ref } from 'react'
import { useTranslation } from 'react-i18next'

import styles from './MessageComposer.module.css'

export function MessageComposer({
  draft,
  disabled,
  sending,
  canCancel,
  cancelling,
  textareaRef,
  onDraftChange,
  onSend,
  onCancel,
}: {
  draft: string
  disabled: boolean
  sending: boolean
  canCancel: boolean
  cancelling: boolean
  textareaRef?: Ref<HTMLTextAreaElement>
  onDraftChange(value: string): void
  onSend(): void
  onCancel(): void
}) {
  const { t } = useTranslation()
  return (
    <div className={styles.composer}>
      <div className={styles.composer__row}>
        <textarea
          ref={textareaRef}
          aria-label={t('workspace.message')}
          rows={1}
          value={draft}
          placeholder={t('workspace.composerPlaceholder')}
          onChange={(event) => onDraftChange(event.target.value)}
          onKeyDown={(event) => {
            if (
              event.key === 'Enter' &&
              !event.shiftKey &&
              !event.nativeEvent.isComposing &&
              event.keyCode !== 229
            ) {
              event.preventDefault()
              if (!disabled && draft.trim()) onSend()
            }
          }}
          className={styles.composer__input}
        />
        <Button type="primary" disabled={disabled || !draft.trim()} loading={sending} onClick={onSend}>
          {t('workspace.send')}
        </Button>
      </div>
      <div className={styles.composer__foot}>
        <span className={styles.composer__hint}>{t('workspace.policyHint')}</span>
        <span className={styles.composer__spacer} />
        <kbd className={styles.composer__kbd}>↵ {t('workspace.sendShortcut')}</kbd>
        <kbd className={styles.composer__kbd}>⇧↵ {t('workspace.newlineShortcut')}</kbd>
        <Button size="small" disabled={!canCancel || cancelling} loading={cancelling} onClick={onCancel}>
          {t('workspace.cancelRun')}
        </Button>
      </div>
    </div>
  )
}
