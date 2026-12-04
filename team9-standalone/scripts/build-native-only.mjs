import { build } from 'esbuild';
import { existsSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';

const workspaces = ['apps', 'packages'].flatMap(group => readdirSync(group).filter(name => existsSync(`${group}/${name}/package.json`)).map(name => `${group}/${name}`));
const manifests = workspaces.map(directory => ({ directory, manifest: JSON.parse(readFileSync(`${directory}/package.json`, 'utf8')) }));
// Linked dependency caches may contain @hsbc links to a different checkout.
// Always resolve workspace imports from this frozen source tree.
const frozenWorkspace = { name: 'frozen-workspace', setup(builder) {
  builder.onResolve({ filter: /^@hsbc\// }, args => {
    const owner = manifests.find(item => args.path === item.manifest.name || args.path.startsWith(item.manifest.name + '/'));
    if (!owner) throw new Error('Unknown workspace import: ' + args.path);
    const key = args.path === owner.manifest.name ? '.' : '.' + args.path.slice(owner.manifest.name.length);
    const source = owner.manifest.exports?.[key];
    if (typeof source !== 'string') throw new Error('Unknown workspace export: ' + args.path);
    return { path: resolve(owner.directory, source) };
  });
}};
// Only third-party packages are external. Workspace imports must be included in each deployable bundle.
const external = [...new Set(manifests.flatMap(({ manifest }) => Object.keys(manifest.dependencies ?? {}).filter(name => !name.startsWith('@hsbc/'))))];
for (const directory of workspaces) rmSync(`${directory}/dist`, { recursive: true, force: true });
const entries = new Map();
for (const { directory, manifest } of manifests.filter(({ directory }) => directory.startsWith('packages/'))) {
  for (const source of Object.values(manifest.exports ?? {})) {
    const entry = `${directory}/${source.replace(/^\.\//, '')}`;
    entries.set(entry.replace('/src/', '/dist/').replace(/\.tsx?$/, '.js'), entry);
  }
}
for (const app of ['api', 'worker']) {
  for (const output of ['application', 'p1']) entries.set(`apps/${app}/dist/${output}.js`, `apps/${app}/src/application.ts`);
  for (const output of ['experiments/p0', 'main']) entries.set(`apps/${app}/dist/${output}.js`, `apps/${app}/src/experiments/p0.ts`);
}
for (const path of ['modules/documents/engine/thread', 'modules/materials/draft-attachments/thread', 'modules/materials/draft-attachments/parser']) {
  entries.set(`packages/server/dist/${path}.js`, `packages/server/src/${path}.ts`);
}
for (const [outfile, entry] of entries) {
  if (!existsSync(entry)) throw new Error(`Missing build entry: ${entry}`);
  const built = await build({ entryPoints: [entry], bundle: true, platform: 'node', format: 'esm', target: 'node24', external, outfile, sourcemap: true, plugins: [frozenWorkspace], metafile: true });
  const foreign = Object.keys(built.metafile.inputs).filter(file => !file.includes('node_modules') && !resolve(file).startsWith(resolve('.') + '/'.replace('/', process.platform === 'win32' ? '\\' : '/')));
  if (foreign.length) throw new Error('Foreign workspace source: ' + foreign.join(','));
  writeFileSync(outfile + '.meta.json', JSON.stringify(built.metafile));
}
console.log(`Built ${entries.size} Node entries only; Web unchanged.`);
