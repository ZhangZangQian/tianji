export type ReferenceSkill = { name: string; description: string }

export type InstalledSkillVersion = {
  id: string
  name: string
  digest: string
  version: string
  description: string
  created_at: string
  enabled: boolean
  assignment_id: string | null
}

export type SkillManagement = {
  profile: string
  reference: ReferenceSkill[]
  installed: InstalledSkillVersion[]
}

export type InstalledSkill = Pick<InstalledSkillVersion, 'name' | 'digest' | 'version'>

export type SkillAssignment = {
  id: string
  installed_skill_id: string
  profile: string
  enabled: boolean
}
