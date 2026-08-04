import { Alert, Button, Drawer, Space, Typography, Upload } from 'antd'
import type { UploadFile, UploadProps } from 'antd'
import { useState } from 'react'

const MAX_PACKAGE_SIZE = 2 * 1024 * 1024

export type SkillPackageDrawerProps = {
  mode: 'install' | 'upgrade'
  skillName?: string
  open: boolean
  pending: boolean
  error: string | null
  onClose(): void
  onSubmit(file: File): Promise<void>
}

function packageError(file: File | null): string | null {
  if (!file) return 'Select a Skill package ZIP file.'
  if (!file.name.toLowerCase().endsWith('.zip')) return 'Skill packages must use a .zip filename.'
  if (file.size <= 0) return 'Skill packages cannot be empty.'
  if (file.size > MAX_PACKAGE_SIZE) return 'Skill packages cannot exceed 2 MiB.'
  return null
}

export function SkillPackageDrawer({ mode, skillName, open, pending, error, onClose, onSubmit }: SkillPackageDrawerProps) {
  const [file, setFile] = useState<File | null>(null)
  const [fileScope, setFileScope] = useState<string | null>(null)
  const [validationError, setValidationError] = useState<string | null>(null)
  const scope = `${mode}:${skillName ?? ''}`
  const selectedFile = fileScope === scope ? file : null

  const uploadProps: UploadProps = {
    accept: '.zip,application/zip,application/x-zip-compressed',
    beforeUpload: () => false,
    fileList: selectedFile ? [{ uid: 'skill-package', name: selectedFile.name, status: 'done', originFileObj: selectedFile as UploadFile['originFileObj'] }] : [],
    maxCount: 1,
    onChange: (info) => {
      if (info.file.status === 'removed') {
        setFile(null)
        setFileScope(null)
        setValidationError(null)
        return
      }
      const selected = info.file instanceof File ? info.file : info.file.originFileObj
      setFile(selected ?? null)
      setFileScope(scope)
      setValidationError(null)
    },
  }

  async function submit() {
    const nextValidationError = packageError(selectedFile)
    if (nextValidationError) {
      setValidationError(nextValidationError)
      return
    }
    if (!selectedFile) return
    try {
      await onSubmit(selectedFile)
      setFile(null)
      setFileScope(null)
      setValidationError(null)
      onClose()
    } catch {
      // The feature supplies the server error through the controlled error prop.
    }
  }

  function close() {
    setFile(null)
    setFileScope(null)
    setValidationError(null)
    onClose()
  }

  const submitLabel = mode === 'install' ? 'Install Skill' : 'Upgrade Skill'
  const displayedError = validationError ?? error

  return (
    <Drawer destroyOnHidden={false} onClose={close} open={open} size="default" title={mode === 'install' ? 'Install Skill' : 'Upgrade Skill'}>
      <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
        {mode === 'upgrade' && <Typography.Text>Skill: {skillName}</Typography.Text>}
        {displayedError && <Alert showIcon title={displayedError} type="error" />}
        <Upload.Dragger aria-label="Skill package ZIP file" {...uploadProps}>
          <Typography.Text strong>Drop a Skill package ZIP here</Typography.Text>
          <br />
          <Typography.Text type="secondary">One ZIP file, up to 2 MiB.</Typography.Text>
        </Upload.Dragger>
        <Button disabled={pending} loading={pending} onClick={submit} type="primary">
          {submitLabel}
        </Button>
      </Space>
    </Drawer>
  )
}
