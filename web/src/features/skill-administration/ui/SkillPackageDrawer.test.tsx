import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import '@/shared/i18n'
import { SkillPackageDrawer } from './SkillPackageDrawer'

const exactLimit = new File([new Uint8Array(2 * 1024 * 1024)], 'safe.zip', { type: 'application/zip' })
const tooLarge = new File([new Uint8Array(2 * 1024 * 1024 + 1)], 'safe.zip', { type: 'application/zip' })

function renderDrawer(overrides: Partial<React.ComponentProps<typeof SkillPackageDrawer>> = {}) {
  const onClose = vi.fn()
  const onSubmit = vi.fn().mockResolvedValue(undefined)
  const rendered = render(
    <SkillPackageDrawer
      error={null}
      mode="install"
      onClose={onClose}
      onSubmit={onSubmit}
      open
      pending={false}
      {...overrides}
    />,
  )
  return { onClose, onSubmit, ...rendered }
}

describe('SkillPackageDrawer', () => {
  it.each([
    ['no file', undefined, 'Select a Skill package ZIP file.'],
    ['an empty ZIP', new File([], 'safe.zip', { type: 'application/zip' }), 'Skill packages cannot be empty.'],
    ['a text file', new File(['not a package'], 'safe.txt', { type: 'text/plain' }), 'Skill packages must use a .zip filename.'],
    ['a ZIP larger than 2 MiB', tooLarge, 'Skill packages cannot exceed 2 MiB.'],
  ])('does not submit %s', async (_, file, expectedError) => {
    const user = userEvent.setup({ applyAccept: false })
    const { onSubmit } = renderDrawer()

    if (file) await user.upload(screen.getByLabelText('Skill package ZIP file'), file)
    await user.click(screen.getByRole('button', { name: 'Install Skill' }))

    expect(onSubmit).not.toHaveBeenCalled()
    expect(screen.getByRole('alert')).toHaveTextContent(expectedError)
  })

  it('accepts a ZIP at exactly the 2 MiB limit', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderDrawer()

    await user.upload(screen.getByLabelText('Skill package ZIP file'), exactLimit)
    await user.click(screen.getByRole('button', { name: 'Install Skill' }))

    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith(exactLimit))
  })

  it('clears the selected file after a successful submission', async () => {
    const user = userEvent.setup()
    const { onClose } = renderDrawer()
    const safe = new File(['PK\u0003\u0004'], 'safe.zip', { type: 'application/zip' })

    await user.upload(screen.getByLabelText('Skill package ZIP file'), safe)
    await user.click(screen.getByRole('button', { name: 'Install Skill' }))

    await waitFor(() => expect(onClose).toHaveBeenCalledOnce())
    expect(screen.queryByText('safe.zip')).not.toBeInTheDocument()
  })

  it('keeps a selected file and Drawer open when submission fails', async () => {
    const user = userEvent.setup()
    const { onSubmit } = renderDrawer({ error: 'The server rejected this package', onSubmit: vi.fn().mockRejectedValue(new Error('failed')) })
    onSubmit.mockRejectedValue(new Error('failed'))
    const safe = new File(['PK\u0003\u0004'], 'safe.zip', { type: 'application/zip' })

    await user.upload(screen.getByLabelText('Skill package ZIP file'), safe)
    await user.click(screen.getByRole('button', { name: 'Install Skill' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('The server rejected this package')
    expect(screen.getByText('safe.zip')).toBeInTheDocument()
    expect(screen.getByRole('dialog')).toBeInTheDocument()
  })

  it('preserves the selected file and error context while a ZIP request is pending', async () => {
    const user = userEvent.setup()
    const { onClose, rerender } = renderDrawer({ error: 'Previous attempt failed' })
    const safe = new File(['PK\u0003\u0004'], 'safe.zip', { type: 'application/zip' })

    await user.upload(screen.getByLabelText('Skill package ZIP file'), safe)
    rerender(
      <SkillPackageDrawer
        error="Previous attempt failed"
        mode="install"
        onClose={onClose}
        onSubmit={vi.fn()}
        open
        pending
      />,
    )

    expect(screen.queryByRole('button', { name: 'Close' })).not.toBeInTheDocument()
    fireEvent.keyDown(document, { key: 'Escape' })
    const mask = document.querySelector('.ant-drawer-mask')
    expect(mask).not.toBeNull()
    fireEvent.click(mask as Element)

    expect(onClose).not.toHaveBeenCalled()
    expect(screen.getByText('safe.zip')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Previous attempt failed')
    expect(screen.queryByTitle('Remove file')).not.toBeInTheDocument()

    rerender(
      <SkillPackageDrawer
        error="Previous attempt failed"
        mode="install"
        onClose={onClose}
        onSubmit={vi.fn()}
        open
        pending={false}
      />,
    )
    await user.click(screen.getByRole('button', { name: 'Close' }))
    expect(onClose).toHaveBeenCalledOnce()
  })

  it('clears the selected file when closed or replaced with another mode', async () => {
    const user = userEvent.setup()
    const { onClose, rerender } = renderDrawer()
    const safe = new File(['PK\u0003\u0004'], 'safe.zip', { type: 'application/zip' })

    await user.upload(screen.getByLabelText('Skill package ZIP file'), safe)
    expect(screen.getByText('safe.zip')).toBeInTheDocument()

    rerender(
      <SkillPackageDrawer key="upgrade:safe" error={null} mode="upgrade" skillName="safe" onClose={onClose} onSubmit={vi.fn()} open pending={false} />,
    )
    expect(screen.queryByText('safe.zip')).not.toBeInTheDocument()
    expect(screen.getByText('Skill: safe')).toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Close' }))
    expect(onClose).toHaveBeenCalledOnce()
  })

  it('does not resurrect a replaced mode\'s selected file or validation error', async () => {
    const user = userEvent.setup({ applyAccept: false })
    const { onClose, rerender } = renderDrawer()
    const nonZip = new File(['not a package'], 'safe.txt', { type: 'text/plain' })

    await user.upload(screen.getByLabelText('Skill package ZIP file'), nonZip)
    await user.click(screen.getByRole('button', { name: 'Install Skill' }))
    expect(screen.getByText('safe.txt')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Skill packages must use a .zip filename.')

    rerender(
      <SkillPackageDrawer key="upgrade:safe" error={null} mode="upgrade" profile="default" skillName="safe" onClose={onClose} onSubmit={vi.fn()} open pending={false} />,
    )
    expect(screen.queryByText('safe.txt')).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()

    rerender(
      <SkillPackageDrawer key="install" error={null} mode="install" onClose={onClose} onSubmit={vi.fn()} open pending={false} />,
    )
    expect(screen.queryByText('safe.txt')).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})
