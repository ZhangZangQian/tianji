const wrapStyle = { wordBreak: 'break-all' } as const

export function EvidenceLink({ uri }: { uri: string }) {
  if (uri.startsWith('evidence:')) return <a href={uri} style={wrapStyle}>{uri}</a>
  return <span style={wrapStyle}>{uri}</span>
}
