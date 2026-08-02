import { Button, Flex, Input } from 'antd'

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
  return (
    <Flex vertical gap={10}>
      <Input.TextArea
        aria-label="Message"
        rows={3}
        value={draft}
        placeholder="What changed in payments?"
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
          Cancel Run
        </Button>
        <Button type="primary" disabled={disabled || !draft.trim()} loading={sending} onClick={onSend}>
          Send
        </Button>
      </Flex>
    </Flex>
  )
}
