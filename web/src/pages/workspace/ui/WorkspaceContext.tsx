import { useTranslation } from 'react-i18next'

import type { ConversationScope } from '@/entities/conversation/api/conversations'

function joinValues(values: string[], fallback: string) {
  return values.length > 0 ? values.join(', ') : fallback
}

export function WorkspaceContext({ scope }: { scope: ConversationScope }) {
  const { t } = useTranslation()
  const notSelected = t('workspace.notSelected')
  const target = [joinValues(scope.cluster_ids, notSelected), joinValues(scope.namespaces, notSelected)].join(' / ')

  return (
    <dl className="tj-workspace-context" aria-label={t('workspace.targetScope')}>
      <div>
        <dt>{t('workspace.environmentLabel')}</dt>
        <dd>{scope.environment || notSelected}</dd>
      </div>
      <div>
        <dt>{t('workspace.scopeLabel')}</dt>
        <dd>{target}</dd>
      </div>
    </dl>
  )
}
