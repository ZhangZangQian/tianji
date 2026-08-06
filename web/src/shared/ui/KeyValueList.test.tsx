import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { KeyValueList } from './KeyValueList'

describe('KeyValueList', () => {
  it('renders each supplied item as a semantic term-description pair', () => {
    const { container } = render(
      <KeyValueList
        items={[
          { key: 'id', label: 'Run ID', value: 'run-abc-123', mono: true },
          { key: 'status', label: 'Status', value: 'Running' },
        ]}
      />,
    )

    const list = container.querySelector('dl')
    expect(list).toBeInTheDocument()
    expect(list).toContainElement(screen.getByText('Run ID', { selector: 'dt' }))
    expect(list).toContainElement(screen.getByText('run-abc-123', { selector: 'dd' }))
    expect(list).toContainElement(screen.getByText('Status', { selector: 'dt' }))
    expect(list).toContainElement(screen.getByText('Running', { selector: 'dd' }))
  })

  it('marks requested values with the mono class', () => {
    render(<KeyValueList items={[{ key: 'id', label: 'ID', value: 'abc', mono: true }]} />)

    expect(screen.getByText('abc', { selector: 'dd' }).className).toMatch(/mono/)
  })

  it('leaves values without the mono option in the default style', () => {
    render(<KeyValueList items={[{ key: 'status', label: 'Status', value: 'Running' }]} />)

    expect(screen.getByText('Running', { selector: 'dd' }).className).not.toMatch(/mono/)
  })
})
