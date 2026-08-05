import { Alert, Button, Drawer, Space, Typography, Upload } from 'antd'
import type { UploadFile, UploadProps } from 'antd'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

const MAX_PACKAGE_SIZE = 2 * 1024 * 1024

export type SkillPackageDrawerProps = {
  mode: 'install' | 'upgrade'
  skillName?: string
  profile?: string
  open: boolean
  pending: boolean
  error: string | null
  onClose(): void
  onSubmit(file: File): Promise<void>
}

export function SkillPackageDrawer({ mode, skillName, profile, open, pending, error, onClose, onSubmit }: SkillPackageDrawerProps) {
  const { t } = useTranslation()
  const [file, setFile] = useState<File | null>(null)
  const [validationError, setValidationError] = useState<string | null>(null)

  function packageError(selected: File | null): string | null {
    if (!selected) return t('skills.validationZipRequired')
    if (!selected.name.toLowerCase().endsWith('.zip')) return t('skills.validationZipExtension')
    if (selected.size <= 0) return t('skills.validationZipEmpty')
    if (selected.size > MAX_PACKAGE_SIZE) return t('skills.validationZipTooLarge')
    return null
  }

  const uploadProps: UploadProps = {
    accept: '.zip,application/zip,application/x-zip-compressed',
    beforeUpload: () => false,
    disabled: pending,
    fileList: file ? [{ uid: 'skill-package', name: file.name, status: 'done', originFileObj: file as UploadFile['originFileObj'] }] : [],
    maxCount: 1,
    onChange: (info) => {
      if (pending) return
      if (info.file.status === 'removed') {
        setFile(null)
        setValidationError(null)
        return
      }
      const selected = info.file instanceof File ? info.file : info.file.originFileObj
      setFile(selected ?? null)
      setValidationError(null)
    },
    showUploadList: { showRemoveIcon: !pending },
  }

  async function submit() {
    const nextValidationError = packageError(file)
    if (nextValidationError) {
      setValidationError(nextValidationError)
      return
    }
    if (!file) return
    try {
      await onSubmit(file)
      setFile(null)
      setValidationError(null)
      onClose()
    } catch {
      // The feature supplies the server error through the controlled error prop.
    }
  }

  function close() {
    if (pending) return
    setFile(null)
    setValidationError(null)
    onClose()
  }

  const submitLabel = mode === 'install' ? t('skills.install') : t('skills.upgradeSkill')
  const displayedError = validationError ?? error

  return (
    <Drawer
      closable={!pending}
      destroyOnHidden={false}
      keyboard={!pending}
      maskClosable={!pending}
      onClose={close}
      open={open}
      size="default"
      title={submitLabel}
    >
      <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
        {mode === 'upgrade' && <Typography.Text>{t('skills.skillField', { name: skillName })}</Typography.Text>}
        {mode === 'upgrade' && profile && <Typography.Text>{t('skills.profileField', { profile })}</Typography.Text>}
        {displayedError && <Alert showIcon title={displayedError} type="error" />}
        <Upload.Dragger aria-label={t('skills.zipAriaLabel')} {...uploadProps}>
          <Typography.Text strong>{t('skills.dropZip')}</Typography.Text>
          <br />
          <Typography.Text type="secondary">{t('skills.zipHint')}</Typography.Text>
        </Upload.Dragger>
        <Button disabled={pending} loading={pending} onClick={submit} type="primary">
          {submitLabel}
        </Button>
      </Space>
    </Drawer>
  )
}
