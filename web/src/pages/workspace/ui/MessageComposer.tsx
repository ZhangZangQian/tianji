import { Button, Flex, Input } from 'antd'
import { useTranslation } from 'react-i18next'

export function MessageComposer({
  draft,
  disabled,
  sending,
  canCancel,
  cancelling,
  onDraftChange,
  onSend,
  onCancel,
}: {
  draft: string
  disabled: boolean
  sending: boolean
  canCancel: boolean
  cancelling: boolean
  onDraftChange(value: string): void
  onSend(): void
  onCancel(): void
}) {
  const { t } = useTranslation()
  return (
    <Flex vertical gap={10}>
      <Input.TextArea
        aria-label={t('workspace.message')}
        rows={3}
        value={draft}
        placeholder={t('workspace.composerPlaceholder')}
        onChange={(event) => onDraftChange(event.target.value)}
        onPressEnter={(event) => {
          if (!event.shiftKey) {
            event.preventDefault()
            if (!disabled && draft.trim()) onSend()
          }
        }}
      />
      <Flex justify="space-between">
        <Button disabled={!canCancel || cancelling} loading={cancelling} onClick={onCancel}>
          {t('workspace.cancelRun')}
        </Button>
        <Button type="primary" disabled={disabled || !draft.trim()} loading={sending} onClick={onSend}>
          {t('workspace.send')}
        </Button>
      </Flex>
    </Flex>
  )
}
