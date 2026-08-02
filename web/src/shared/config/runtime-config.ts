export function apiPath(path: string): string {
  if (!path.startsWith('/') || path.startsWith('//')) {
    throw new Error('API paths must be same-origin absolute paths')
  }
  return path
}
