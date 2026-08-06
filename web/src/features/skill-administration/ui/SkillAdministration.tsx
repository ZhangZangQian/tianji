import { App, Alert, Button, Card, Input, Space, Spin, Typography } from 'antd'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'

import { layoutTokens } from '@/app/theme/tokens'
import { SkillVersionTable } from '@/entities/skill/ui/SkillVersionTable'
import type { InstalledSkillVersion } from '@/entities/skill/model/types'
import { isSkillProfileIdentifier } from '@/entities/skill/model/profile'
import {
  useInstallSkill,
  useSetSkillEnabled,
  useSkillManagement,
  useUpgradeSkill,
} from '@/features/skill-administration/api/useSkillAdministration'
import { useAuthStore } from '@/shared/auth/auth-store'

import { SkillPackageDrawer } from './SkillPackageDrawer'

type DrawerState = { mode: 'install' } | { mode: 'upgrade'; skillName: string; versionId: string; profile: string }

export function SkillAdministration() {
  const token = useAuthStore((state) => state.token)
  return <SkillAdministrationContent key={token ?? 'unauthenticated'} />
}

function SkillAdministrationContent() {
  const { message } = App.useApp()
  const { t } = useTranslation()
  const [profileInput, setProfileInput] = useState('default')
  const [drawer, setDrawer] = useState<DrawerState | null>(null)
  const [drawerError, setDrawerError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [pendingVersionId, setPendingVersionId] = useState<string | null>(null)
  const profile = profileInput.trim()
  const validProfile = isSkillProfileIdentifier(profile)
  const management = useSkillManagement(profile)
  const install = useInstallSkill()
  const setEnabled = useSetSkillEnabled()
  const upgrade = useUpgradeSkill()

  function errorText(error: unknown): string {
    return error instanceof Error && error.message.trim() ? error.message : t('skills.requestFailed')
  }

  function openDrawer(nextDrawer: DrawerState) {
    setDrawerError(null)
    setDrawer(nextDrawer)
  }

  function closeDrawer() {
    setDrawerError(null)
    setDrawer(null)
  }

  async function submitPackage(file: File): Promise<void> {
    setDrawerError(null)
    try {
      if (drawer?.mode === 'upgrade') {
        setPendingVersionId(drawer.versionId)
        await upgrade.mutateAsync({ name: drawer.skillName, profile: drawer.profile, file })
        message.success(t('skills.upgraded', { name: drawer.skillName }))
      } else {
        const result = await install.mutateAsync(file)
        message.success(t('skills.installed', { name: result.name, digest: result.digest.slice(0, 8) }))
      }
    } catch (error) {
      setDrawerError(errorText(error))
      throw error
    } finally {
      setPendingVersionId(null)
    }
  }

  async function changeEnabled(version: InstalledSkillVersion, enabled: boolean) {
    setActionError(null)
    setPendingVersionId(version.id)
    try {
      await setEnabled.mutateAsync({
        name: version.name,
        digest: version.digest,
        profile,
        enabled,
      })
      message.success(t(enabled ? 'skills.enabledToast' : 'skills.disabledToast', { name: version.name }))
    } catch (error) {
      setActionError(errorText(error))
    } finally {
      setPendingVersionId(null)
    }
  }

  const pendingIds = pendingVersionId
    ? [pendingVersionId]
    : []

  return (
    <Card
      extra={<Button onClick={() => openDrawer({ mode: 'install' })} type="primary">{t('skills.install')}</Button>}
      size="small"
      title={t('skills.forProfile', { profile: validProfile ? profile : t('skills.invalidProfile') })}
    >
      <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
        <Typography.Paragraph type="secondary">{t('skills.manageHint')}</Typography.Paragraph>
        <label htmlFor="skill-profile-input">
          <Typography.Text strong>{t('skills.agentProfile')}</Typography.Text>
        </label>
        <Input
          aria-label={t('skills.agentProfile')}
          id="skill-profile-input"
          onChange={(event) => setProfileInput(event.target.value)}
          status={profileInput && !validProfile ? 'error' : undefined}
          value={profileInput}
        />
        {!validProfile && <Alert title={t('skills.validationProfileIdentifier')} type="warning" />}
        {actionError && <Alert showIcon title={actionError} type="error" />}
        {management.isError ? (
          <Alert
            action={(
              <Button
                aria-label={t('skills.retryAria')}
                loading={management.isFetching}
                onClick={() => void management.refetch()}
                size="small"
              >
                {t('skills.retry')}
              </Button>
            )}
            showIcon
            title={errorText(management.error)}
            type="error"
          />
        ) : (
          <>
            <Card size="small" title={t('skills.referenceSkills')}>
              <Typography.Text type="secondary">{t('skills.referenceDescription')}</Typography.Text>
              <Space orientation="vertical" size="small" style={{ display: 'flex' }}>
                {(management.data?.reference ?? []).map((reference) => (
                  <Space key={reference.name} orientation="vertical" size={layoutTokens.zero}>
                    <Typography.Text strong>{reference.name}</Typography.Text>
                    <Typography.Text>{reference.description}</Typography.Text>
                  </Space>
                ))}
                {!management.data?.reference?.length && (
                  <Typography.Text type="secondary">
                    {validProfile ? t('skills.noReferenceSkills') : t('skills.enterValidProfile')}
                  </Typography.Text>
                )}
              </Space>
            </Card>
            <Typography.Title level={4}>
              {t('skills.installedVersions', { name: validProfile ? profile : t('skills.invalidProfilePhrase') })}
            </Typography.Title>
            {management.isLoading ? (
              <Spin aria-label={t('skills.loadingAria')} />
            ) : (
              <SkillVersionTable
                onSetEnabled={changeEnabled}
                onUpgrade={(version) => openDrawer({ mode: 'upgrade', skillName: version.name, versionId: version.id, profile })}
                pendingIds={pendingIds}
                versions={management.data?.installed ?? []}
              />
            )}
          </>
        )}
      </Space>
      {drawer && (
        <SkillPackageDrawer
          key={`${drawer.mode}:${drawer.mode === 'upgrade' ? drawer.skillName : ''}`}
          error={drawerError}
          mode={drawer.mode}
          onClose={closeDrawer}
          onSubmit={submitPackage}
          open
          pending={drawer.mode === 'install' ? install.isPending : upgrade.isPending}
          skillName={drawer.mode === 'upgrade' ? drawer.skillName : undefined}
          profile={drawer.mode === 'upgrade' ? drawer.profile : undefined}
        />
      )}
    </Card>
  )
}
