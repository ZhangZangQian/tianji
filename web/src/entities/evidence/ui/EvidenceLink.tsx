export function EvidenceLink({ uri }: { uri: string }) {
  if (uri.startsWith('evidence:')) return <a href={uri}>{uri}</a>
  return <span>{uri}</span>
}
