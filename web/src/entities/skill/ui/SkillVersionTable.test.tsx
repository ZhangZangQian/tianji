import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import '@/shared/i18n'
import type { InstalledSkillVersion } from '@/entities/skill/model/types'

import { SkillVersionTable } from './SkillVersionTable'

const versions: InstalledSkillVersion[] = [
  {
    id: 'installed-1',
    name: 'safe',
    digest: 'abcdef1234567890',
    version: 'abcdef1234567890',
    description: 'Use this Skill safely.',
    created_at: '2026-08-04T12:30:00Z',
    enabled: true,
    assignment_id: 'assignment-1',
  },
  {
    id: 'installed-2',
    name: 'audit',
    digest: '12345678abcdef00',
    version: '12345678abcdef00',
    description: 'Review evidence.',
    created_at: '2026-08-03T12:30:00Z',
    enabled: false,
    assignment_id: null,
  },
]

describe('SkillVersionTable', () => {
  it('renders installed version details and profile-specific actions', async () => {
    const user = userEvent.setup()
    const onSetEnabled = vi.fn()
    const onUpgrade = vi.fn()

    const { container } = render(
      <SkillVersionTable
        versions={versions}
        pendingIds={[]}
        onSetEnabled={onSetEnabled}
        onUpgrade={onUpgrade}
      />,
    )

    expect(screen.getByText('safe')).toBeInTheDocument()
    expect(screen.getByText('Use this Skill safely.')).toBeInTheDocument()
    expect(screen.getByText('abcdef12')).toHaveAttribute('title', 'abcdef1234567890')
    expect(screen.getByText(/2026-08-04/)).toBeInTheDocument()
    expect(screen.getByText('Enabled')).toBeInTheDocument()
    expect(screen.getByText('Disabled')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Disable safe version abcdef12' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Enable audit version 12345678' })).toBeInTheDocument()
    expect(container.querySelector('table')).toHaveStyle({ width: '880px' })

    await user.click(screen.getByRole('button', { name: 'Upgrade audit version 12345678' }))
    expect(onUpgrade).toHaveBeenCalledWith(versions[1])
    await user.click(screen.getByRole('button', { name: 'Enable audit version 12345678' }))
    expect(onSetEnabled).toHaveBeenCalledWith(versions[1], true)
  })

  it('requires confirmation before disabling an enabled Skill and treats cancellation as inert', async () => {
    const user = userEvent.setup()
    const onSetEnabled = vi.fn()
    render(
      <SkillVersionTable
        versions={versions}
        pendingIds={[]}
        onSetEnabled={onSetEnabled}
        onUpgrade={vi.fn()}
      />,
    )

    const disable = screen.getByRole('button', { name: 'Disable safe version abcdef12' })
    expect(disable).toHaveClass('ant-btn-dangerous')
    await user.click(disable)

    expect(onSetEnabled).not.toHaveBeenCalled()
    const dialog = screen.getByRole('dialog', { name: 'Disable safe version abcdef12' })
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))

    expect(onSetEnabled).not.toHaveBeenCalled()
    expect(screen.queryByRole('dialog', { name: 'Disable safe version abcdef12' })).not.toBeInTheDocument()
  })

  it('disables an enabled Skill only after confirmation', async () => {
    const user = userEvent.setup()
    const onSetEnabled = vi.fn()
    render(
      <SkillVersionTable
        versions={versions}
        pendingIds={[]}
        onSetEnabled={onSetEnabled}
        onUpgrade={vi.fn()}
      />,
    )

    await user.click(screen.getByRole('button', { name: 'Disable safe version abcdef12' }))
    const dialog = screen.getByRole('dialog', { name: 'Disable safe version abcdef12' })
    await user.click(within(dialog).getByRole('button', { name: 'Disable' }))

    expect(onSetEnabled).toHaveBeenCalledOnce()
    expect(onSetEnabled).toHaveBeenCalledWith(versions[0], false)
  })

  it('disables pending row actions and exposes their busy state', () => {
    render(
      <SkillVersionTable
        versions={versions}
        pendingIds={['installed-1']}
        onSetEnabled={vi.fn()}
        onUpgrade={vi.fn()}
      />,
    )

    expect(screen.getByRole('button', { name: 'Disable safe version abcdef12' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Upgrade safe version abcdef12' })).toBeDisabled()
    expect(screen.getByRole('row', { name: /safe/i })).toHaveAttribute('aria-busy', 'true')
  })

  it('groups multiple immutable versions under one Skill name cell', () => {
    render(
      <SkillVersionTable
        versions={[
          versions[0],
          {
            ...versions[0],
            id: 'installed-safe-old',
            digest: 'fedcba9876543210',
            version: 'fedcba9876543210',
            created_at: '2026-08-03T12:30:00Z',
            enabled: false,
            assignment_id: 'assignment-old',
          },
          versions[1],
        ]}
        pendingIds={[]}
        onSetEnabled={vi.fn()}
        onUpgrade={vi.fn()}
      />,
    )

    expect(screen.getAllByText('safe')).toHaveLength(1)
    expect(screen.getByText('safe').closest('td')).toHaveAttribute('rowspan', '2')
  })

  it('shows a helpful empty state', () => {
    render(
      <SkillVersionTable versions={[]} pendingIds={[]} onSetEnabled={vi.fn()} onUpgrade={vi.fn()} />,
    )

    expect(
      screen.getByText('No organization Skills installed. Use Install Skill to add the first package.'),
    ).toBeInTheDocument()
  })

  it('renders script-shaped descriptions as inert text', () => {
    render(
      <SkillVersionTable
        versions={[{ ...versions[0], description: '<script>window.hacked = true</script>' }]}
        pendingIds={[]}
        onSetEnabled={vi.fn()}
        onUpgrade={vi.fn()}
      />,
    )

    expect(screen.getByText('<script>window.hacked = true</script>')).toBeInTheDocument()
    expect(document.querySelector('script')).toBeNull()
  })
})
