import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { EvidenceLink } from './EvidenceLink'
import styles from './EvidenceLink.module.css'

describe('EvidenceLink', () => {
  it('wraps long evidence URIs so they cannot overflow the rail', () => {
    const longUri = `evidence:{"data":{"clusters":[]},"error_code":null,"evidence_refs":[],"retryable":false,"status":"success","summary":"${'x'.repeat(500)}"}`
    render(<EvidenceLink uri={longUri} />)
    const el = screen.getByText(longUri)
    expect((el as HTMLElement).style.wordBreak).toBe('break-all')
    expect(el).toHaveClass(styles.evidenceLink)
  })

  it('renders non-evidence URIs as plain wrapped text', () => {
    render(<EvidenceLink uri="s3://bucket/evidence/artifact.json" />)
    const el = screen.getByText('s3://bucket/evidence/artifact.json')
    expect(el.tagName).toBe('SPAN')
    expect((el as HTMLElement).style.wordBreak).toBe('break-all')
    expect(el).toHaveClass(styles.evidenceLink)
  })
})
