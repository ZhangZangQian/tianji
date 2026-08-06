import styles from './EvidenceLink.module.css'

const wrapStyle = { wordBreak: 'break-all' } as const

/** Evidence URIs render as monospace text; only `evidence:` refs become links. */
export function EvidenceLink({ uri }: { uri: string }) {
  if (uri.startsWith('evidence:')) {
    return (
      <a href={uri} className={styles.evidenceLink} style={wrapStyle}>
        {uri}
      </a>
    )
  }
  return (
    <span className={styles.evidenceLink} style={wrapStyle}>
      {uri}
    </span>
  )
}
