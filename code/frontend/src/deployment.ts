/** Vite's build base is shared by routes, resources and browser credentials. */
export const appBase = import.meta.env.BASE_URL || '/'

export function appPath(path: string): string {
  if (!path.startsWith('/') || path.startsWith('//') || appBase === '/' || path.startsWith(appBase)) return path
  return `${appBase}${path.slice(1)}`
}

export function authStorageKey(name: string): string {
  const scope = appBase.replace(/^\/+|\/+$/g, '').replace(/\//g, '-')
  return scope ? `team8-${scope}-${name}` : name
}
