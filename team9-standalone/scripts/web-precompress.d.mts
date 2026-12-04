export const PRECOMPRESSED_EXTENSIONS: Set<string>;
export const PRECOMPRESS_MIN_BYTES: number;
export function gzipDeterministic(bytes: Uint8Array): Buffer;
export function precompressDirectory(directory: string): { name: string; bytes: number; gzipBytes: number }[];
