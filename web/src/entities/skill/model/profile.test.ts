import { describe, expect, it } from 'vitest'

import { isSkillProfileIdentifier } from './profile'

describe('isSkillProfileIdentifier', () => {
  it.each([
    ['default', true],
    ['profile_1', true],
    ['profile-1', true],
    ['', false],
    ['not/a-profile', false],
    [`a${'b'.repeat(127)}`, true],
    [`a${'b'.repeat(128)}`, false],
  ])('validates %s at the shared API boundary', (profile, expected) => {
    expect(isSkillProfileIdentifier(profile)).toBe(expected)
  })
})
