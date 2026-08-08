import { Alert, AutoComplete, Select } from 'antd'
import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'

import type { ConversationScope } from '@/entities/conversation/api/conversations'
import { ApiError } from '@/shared/api/ApiError'

import { useWorkspaceTargets } from '../api/useWorkspaceTargets'

type WorkspaceScopeSelectorProps = {
  scope: ConversationScope
  locked: boolean
  disabled: boolean
  onChange(scope: ConversationScope): void
}

export function WorkspaceScopeSelector({
  scope,
  locked,
  disabled,
  onChange,
}: WorkspaceScopeSelectorProps) {
  const { t } = useTranslation()
  const targets = useWorkspaceTargets()
  const catalog = targets.data
  const environmentOptions = useMemo(
    () => (catalog?.environments ?? []).map(({ name }) => ({ label: name, value: name })),
    [catalog?.environments],
  )
  const clusterOptions = useMemo(
    () =>
      (catalog?.clusters ?? [])
        .filter(
          (cluster) =>
            Boolean(scope.environment) &&
            (cluster.environment === null || cluster.environment === scope.environment),
        )
        .map((cluster) => ({ label: cluster.name, value: cluster.external_id })),
    [catalog?.clusters, scope.environment],
  )
  const namespaceOptions = useMemo(
    () => (catalog?.namespaces ?? []).map((namespace) => ({ label: namespace, value: namespace })),
    [catalog?.namespaces],
  )

  if (locked) {
    const namespaces =
      scope.namespaces.length > 0
        ? scope.namespaces.join(', ')
        : t('workspace.clusterWideNamespaces')
    return (
      <dl className="tj-workspace-context" aria-label={t('workspace.targetScope')}>
        <div>
          <dt>{t('workspace.environmentLabel')}</dt>
          <dd>{scope.environment || t('workspace.notSelected')}</dd>
        </div>
        <div>
          <dt>{t('workspace.scopeLabel')}</dt>
          <dd className="tj-workspace-context__summary">
            <span>
              <b>{t('workspace.clustersLabel')}</b> {joinValues(scope.cluster_ids, t('workspace.notSelected'))}
            </span>
            <span>
              <b>{t('workspace.namespacesLabel')}</b> {namespaces}
            </span>
          </dd>
        </div>
      </dl>
    )
  }

  const controlsDisabled = disabled || targets.isLoading || !catalog
  const changeEnvironment = (environment: string) => {
    const normalized = environment.trim()
    const nextEnvironment = normalized || null
    const allowedClusters = new Set(
      (catalog?.clusters ?? [])
        .filter(
          (cluster) =>
            nextEnvironment !== null &&
            (cluster.environment === null || cluster.environment === nextEnvironment),
        )
        .map((cluster) => cluster.external_id),
    )
    onChange({
      ...scope,
      environment: nextEnvironment,
      cluster_ids: scope.cluster_ids.filter((clusterId) => allowedClusters.has(clusterId)),
    })
  }

  return (
    <div className="tj-workspace-context tj-workspace-context--editable" aria-label={t('workspace.targetScope')}>
      <div className="tj-workspace-context__field">
        <label htmlFor="workspace-environment">{t('workspace.environmentLabel')}</label>
        {catalog?.allow_custom_environment ? (
          <AutoComplete
            id="workspace-environment"
            aria-label={t('workspace.environmentLabel')}
            allowClear
            disabled={controlsDisabled}
            options={environmentOptions}
            placeholder={t('workspace.environmentPlaceholder')}
            status={!scope.environment && !targets.isLoading ? 'error' : undefined}
            value={scope.environment ?? ''}
            onChange={changeEnvironment}
          />
        ) : (
          <Select
            id="workspace-environment"
            aria-label={t('workspace.environmentLabel')}
            allowClear
            disabled={controlsDisabled}
            options={environmentOptions}
            placeholder={t('workspace.environmentPlaceholder')}
            status={!scope.environment && !targets.isLoading ? 'error' : undefined}
            value={scope.environment ?? undefined}
            onChange={(value) => changeEnvironment(value ?? '')}
          />
        )}
        {!scope.environment && !targets.isLoading ? (
          <span className="tj-workspace-context__hint">{t('workspace.environmentRequired')}</span>
        ) : null}
      </div>
      <div className="tj-workspace-context__scope">
        <span className="tj-workspace-context__group-label">{t('workspace.scopeLabel')}</span>
        <div className="tj-workspace-context__field">
          <label htmlFor="workspace-clusters">{t('workspace.clustersLabel')}</label>
          <Select
            id="workspace-clusters"
            aria-label={t('workspace.clustersLabel')}
            mode="multiple"
            allowClear
            disabled={controlsDisabled || !scope.environment}
            options={clusterOptions}
            placeholder={t('workspace.clustersPlaceholder')}
            status={scope.environment && scope.cluster_ids.length === 0 ? 'error' : undefined}
            value={scope.cluster_ids}
            onChange={(clusterIds) => onChange({ ...scope, cluster_ids: clusterIds })}
          />
          {scope.environment && scope.cluster_ids.length === 0 ? (
            <span className="tj-workspace-context__hint">{t('workspace.clusterRequired')}</span>
          ) : null}
        </div>
        <div className="tj-workspace-context__field">
          <label htmlFor="workspace-namespaces">{t('workspace.namespacesLabel')}</label>
          <Select
            id="workspace-namespaces"
            aria-label={t('workspace.namespacesLabel')}
            mode={catalog?.allow_custom_namespaces ? 'tags' : 'multiple'}
            allowClear
            disabled={controlsDisabled || !scope.environment}
            options={namespaceOptions}
            placeholder={t('workspace.namespacesPlaceholder')}
            tokenSeparators={[',']}
            value={scope.namespaces}
            onChange={(namespaces) => onChange({ ...scope, namespaces })}
          />
          <span className="tj-workspace-context__hint">
            {scope.namespaces.length === 0
              ? t('workspace.clusterWideNamespaceHint')
              : t('workspace.namespaceMutationHint')}
          </span>
        </div>
      </div>
      {targets.error ? (
        <Alert
          className="tj-workspace-context__error"
          type="error"
          showIcon
          message={targets.error instanceof ApiError ? targets.error.detail : t('common.requestFailed')}
        />
      ) : null}
    </div>
  )
}

function joinValues(values: string[], fallback: string) {
  return values.length > 0 ? values.join(', ') : fallback
}
