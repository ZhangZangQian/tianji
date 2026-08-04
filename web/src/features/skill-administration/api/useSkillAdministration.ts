import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import {
  getSkillManagement,
  installSkill,
  setSkillEnabled,
  skillKeys,
  upgradeSkill,
} from '@/entities/skill/api/skills'
import { useAuthStore } from '@/features/auth-session/model/auth-store'

type SetSkillEnabledVariables = {
  name: string
  digest: string
  profile: string
  enabled: boolean
}

type UpgradeSkillVariables = {
  name: string
  profile: string
  file: File
}

function requireBearerToken(): string {
  const token = useAuthStore.getState().token
  if (!token) throw new Error('Bearer token required')
  return token
}

export function useSkillManagement(profile: string) {
  const token = useAuthStore((state) => state.token)
  return useQuery({
    queryKey: skillKeys.management(profile),
    queryFn: () => getSkillManagement(requireBearerToken(), profile),
    enabled: Boolean(token),
  })
}

export function useInstallSkill() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (file: File) => installSkill(requireBearerToken(), file),
    onSuccess: () => client.invalidateQueries({ queryKey: skillKeys.all }),
  })
}

export function useSetSkillEnabled() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (variables: SetSkillEnabledVariables) =>
      setSkillEnabled(requireBearerToken(), variables),
    onSuccess: () => client.invalidateQueries({ queryKey: skillKeys.all }),
  })
}

export function useUpgradeSkill() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (variables: UpgradeSkillVariables) => upgradeSkill(requireBearerToken(), variables),
    onSuccess: () => client.invalidateQueries({ queryKey: skillKeys.all }),
  })
}
