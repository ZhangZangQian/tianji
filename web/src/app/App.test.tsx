import { render, screen } from '@testing-library/react'
import { expect, it } from 'vitest'

import { App } from './App'

it('renders the operations workbench shell', () => {
  render(<App />)
  expect(screen.getByRole('navigation', { name: 'Tianji Operations' })).toBeInTheDocument()
  expect(screen.getByRole('main')).toBeInTheDocument()
})
