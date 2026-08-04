import { App, Alert, Button, Card, Input, Space, Spin, Typography } from 'antd'
import { useState } from 'react'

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

function errorText(error: unknown): string {
  return error instanceof Error && error.message.trim() ? error.message : 'Skill request failed'
}

export function SkillAdministration() {
  const token = useAuthStore((state) => state.token)
  return <SkillAdministrationContent key={token ?? 'unauthenticated'} />
}

function SkillAdministrationContent() {
  const { message } = App.useApp()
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
        message.success(`Upgraded ${drawer.skillName}`)
      } else {
        const result = await install.mutateAsync(file)
        message.success(`Installed ${result.name} (${result.digest.slice(0, 8)})`)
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
      message.success(`${enabled ? 'Enabled' : 'Disabled'} ${version.name}`)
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
      extra={<Button onClick={() => openDrawer({ mode: 'install' })} type="primary">Install Skill</Button>}
      size="small"
      title={`Skills for Agent profile ${validProfile ? profile : 'invalid'}`}
    >
      <Space orientation="vertical" size="middle" style={{ width: '100%' }}>
        <Typography.Paragraph type="secondary">
          Manage immutable organization Skill versions and their selected-profile activation.
        </Typography.Paragraph>
        <label htmlFor="skill-profile-input">
          <Typography.Text strong>Agent profile</Typography.Text>
        </label>
        <Input
          aria-label="Agent profile"
          id="skill-profile-input"
          onChange={(event) => setProfileInput(event.target.value)}
          status={profileInput && !validProfile ? 'error' : undefined}
          value={profileInput}
        />
        {!validProfile && <Alert title="Use an identifier containing letters, numbers, underscores, or hyphens." type="warning" />}
        {actionError && <Alert showIcon title={actionError} type="error" />}
        {management.isError ? (
          <Alert
            action={(
              <Button
                aria-label="Retry Skill management"
                loading={management.isFetching}
                onClick={() => void management.refetch()}
                size="small"
              >
                Retry
              </Button>
            )}
            showIcon
            title={errorText(management.error)}
            type="error"
          />
        ) : (
          <>
            <Card size="small" title="Reference Skills">
              <Typography.Text type="secondary">Built-in, read-only reference Skills</Typography.Text>
              <Space orientation="vertical" size="small" style={{ display: 'flex' }}>
                {(management.data?.reference ?? []).map((reference) => (
                  <Space key={reference.name} orientation="vertical" size={0}>
                    <Typography.Text strong>{reference.name}</Typography.Text>
                    <Typography.Text>{reference.description}</Typography.Text>
                  </Space>
                ))}
                {!management.data?.reference?.length && (
                  <Typography.Text type="secondary">
                    {validProfile ? 'No reference Skills available' : 'Enter a valid profile'}
                  </Typography.Text>
                )}
              </Space>
            </Card>
            <Typography.Title level={4}>Installed versions for {validProfile ? profile : 'an invalid profile'}</Typography.Title>
            {management.isLoading ? (
              <Spin aria-label="Loading Skills" />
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
