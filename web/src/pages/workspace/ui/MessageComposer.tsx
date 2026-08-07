import { SendOutlined, StopOutlined } from '@ant-design/icons'
import { Button } from 'antd'
import type { Ref } from 'react'
import { useTranslation } from 'react-i18next'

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
    <div className="tj-cmd">
      <div className="tj-cmd__row">
        <textarea
          ref={textareaRef}
          aria-label={t('workspace.message')}
          rows={1}
          value={draft}
          placeholder={t('workspace.composerPlaceholder')}
          onChange={(event) => onDraftChange(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey) {
              event.preventDefault()
              if (!disabled && draft.trim()) onSend()
            }
          }}
        />
        <Button
          className="tj-cmd__send"
          type="primary"
          icon={<SendOutlined />}
          aria-label={t('workspace.send')}
          disabled={disabled || !draft.trim()}
          loading={sending}
          onClick={onSend}
        />
      </div>
      <div className="tj-cmd__foot">
        <span className="tj-policy">{t('workspace.policyHint')}</span>
        <span className="tj-cmd__spacer" />
        <span className="tj-kbd">Enter {t('workspace.sendShortcut')}</span>
        <span className="tj-kbd">Shift + Enter {t('workspace.newlineShortcut')}</span>
        {canCancel && (
          <Button
            className="tj-cmd__cancel"
            size="small"
            icon={<StopOutlined />}
            aria-label={t('workspace.cancelRun')}
            disabled={cancelling}
            loading={cancelling}
            onClick={onCancel}
          />
        )}
      </div>
    </div>
  )
}
