/** Deployment paths only; original evidence IDs and external URLs are untouched. */
export const unifiedMount = import.meta.env.BASE_URL === '/guarantee/';
export function appPath(path:string) {
  const base=import.meta.env.BASE_URL || '/';
  return path.startsWith('/') && !path.startsWith('//') && base!=='/' && !path.startsWith(base)
    ? base+path.slice(1) : path;
}
