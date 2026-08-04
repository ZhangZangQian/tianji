const SKILL_PROFILE_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/

export function isSkillProfileIdentifier(profile: string): boolean {
  return SKILL_PROFILE_PATTERN.test(profile)
}
