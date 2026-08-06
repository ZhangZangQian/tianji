import { Button, Flex } from 'antd'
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
    <Flex vertical gap={10}>
      <div className="tj-cmd">
        <div className="tj-cmd__row">
          <span className="tj-cmd__prompt" aria-hidden="true">
            ▸
          </span>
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
            style={{
              flex: 1,
              border: 0,
              background: 'transparent',
              resize: 'none',
              fontFamily: 'var(--tianji-sans)',
              fontSize: 13.5,
              lineHeight: 1.5,
              color: 'var(--tianji-ink)',
              minHeight: 44,
              maxHeight: 150,
              outline: 'none',
              padding: '2px 0',
            }}
          />
          <Button type="primary" disabled={disabled || !draft.trim()} loading={sending} onClick={onSend}>
            {t('workspace.send')}
          </Button>
        </div>
        <div className="tj-cmd__foot">
          <span className="tj-policy">
            <span className="tj-policy__dot">●</span> {t('workspace.policyHint')}
          </span>
          <span style={{ flex: 1 }} />
          <span className="tj-kbd">↵ {t('workspace.sendShortcut')}</span>
          <span className="tj-kbd">⇧↵ {t('workspace.newlineShortcut')}</span>
          <Button
            size="small"
            disabled={!canCancel || cancelling}
            loading={cancelling}
            onClick={onCancel}
          >
            {t('workspace.cancelRun')}
          </Button>
        </div>
      </div>
    </Flex>
  )
}
