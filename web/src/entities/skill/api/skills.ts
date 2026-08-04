import type { InstalledSkill, SkillAssignment, SkillManagement } from '@/entities/skill/model/types'
import { apiRequest } from '@/shared/api/api-client'

export const skillKeys = {
  all: ['admin', 'skills'] as const,
  management: (profile: string) => [...skillKeys.all, 'management', profile] as const,
}

export function getSkillManagement(token: string, profile: string): Promise<SkillManagement> {
  return apiRequest(`/v1/admin/skills?profile=${encodeURIComponent(profile)}`, { token })
}

export function installSkill(token: string, file: File): Promise<InstalledSkill> {
  return apiRequest('/v1/admin/skills/install', { method: 'POST', token, body: file })
}

export function setSkillEnabled(
  token: string,
  {
    name,
    digest,
    profile,
    enabled,
  }: { name: string; digest: string; profile: string; enabled: boolean },
): Promise<SkillAssignment> {
  const action = enabled ? 'enable' : 'disable'
  return apiRequest(
    `/v1/admin/skills/${encodeURIComponent(name)}/${encodeURIComponent(digest)}/${action}?profile=${encodeURIComponent(profile)}`,
    { method: 'POST', token },
  )
}

export function upgradeSkill(
  token: string,
  { name, profile, file }: { name: string; profile: string; file: File },
): Promise<SkillAssignment> {
  return apiRequest(
    `/v1/admin/skills/${encodeURIComponent(name)}/upgrade?profile=${encodeURIComponent(profile)}`,
    { method: 'POST', token, body: file },
  )
}
