import { readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { extname, join } from 'node:path';
import { gzipSync } from 'node:zlib';

// Text types Nginx `gzip_static` may serve from /assets/. Images, fonts and archives are already compressed.
export const PRECOMPRESSED_EXTENSIONS = new Set(['.js', '.mjs', '.css', '.svg', '.json', '.map', '.wasm', '.txt']);
// Below this size the gzip framing outweighs the saving; Nginx then serves the original.
export const PRECOMPRESS_MIN_BYTES = 1024;

/**
 * Same input, same bytes: zlib level 9, header MTIME 0 (Node never writes a file name or time) and
 * the OS byte fixed to 255 ("unknown"), which otherwise differs between macOS and Linux zlib builds.
 * The release tool hashes these files with the rest of apps/web/dist.
 */
export function gzipDeterministic(bytes) {
  const compressed = gzipSync(bytes, { level: 9 });
  compressed[9] = 255;
  return compressed;
}

/** Writes `<file>.gz` beside each eligible regular file in `directory` (not recursive) and returns what it wrote. */
export function precompressDirectory(directory) {
  const written = [];
  const files = readdirSync(directory, { withFileTypes: true }).filter(entry => entry.isFile()).map(entry => entry.name).sort();
  for (const name of files) {
    if (!PRECOMPRESSED_EXTENSIONS.has(extname(name))) continue;
    const path = join(directory, name);
    const source = readFileSync(path);
    if (source.length < PRECOMPRESS_MIN_BYTES) continue;
    const compressed = gzipDeterministic(source);
    if (compressed.length >= source.length) continue;
    writeFileSync(`${path}.gz`, compressed);
    written.push({ name, bytes: source.length, gzipBytes: compressed.length });
  }
  return written;
}
