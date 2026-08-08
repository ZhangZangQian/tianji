import { apiRequest } from '@/shared/api/api-client'

export const workspaceTargetKeys = {
  all: ['workspace-targets'] as const,
}

export type WorkspaceEnvironmentTarget = {
  name: string
}

export type WorkspaceClusterTarget = {
  external_id: string
  name: string
  environment: string | null
}

export type WorkspaceTargetCatalog = {
  environments: WorkspaceEnvironmentTarget[]
  clusters: WorkspaceClusterTarget[]
  namespaces: string[]
  allow_custom_environment: boolean
  allow_custom_namespaces: boolean
}

export function getWorkspaceTargets(token: string): Promise<WorkspaceTargetCatalog> {
  return apiRequest('/v1/workspace/targets', { token })
}
