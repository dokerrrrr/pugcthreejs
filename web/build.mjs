import { createHash } from 'node:crypto';
import { mkdir, readFile, readdir, rm, writeFile } from 'node:fs/promises';
import { basename, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';
import { build } from 'esbuild';

const outdir = fileURLToPath(new URL('../pugc_toolkit/web/', import.meta.url));
const check = process.argv.length === 3 && process.argv[2] === '--check';
if (process.argv.length > 2 && !check) throw new Error('Usage: node build.mjs [--check]');
// These format limits match pugc_toolkit/web_assets.py.
const partSize = 24 * 1024;
const maxParts = 16;
const maxSourceSize = 2 * 1024 * 1024;
const sha256 = bytes => createHash('sha256').update(bytes).digest('hex');
const { outputFiles } = await build({
  entryPoints: ['render.js'],
  bundle: true,
  minify: true,
  format: 'esm',
  target: 'es2022',
  legalComments: 'linked',
  outdir,
  write: false,
});
const generated = new Map(outputFiles.map(file => [basename(file.path), Buffer.from(file.contents)]));
const source = generated.get('render.js');
generated.delete('render.js');
generated.set('render.html', await readFile(new URL('render.html', import.meta.url)));
const compressed = gzipSync(source, { level: 9 });
if (source.length > maxSourceSize || compressed.length > maxParts * partSize) {
  throw new Error('Renderer bundle exceeds its format limits');
}
const parts = [];
for (let i = 0; i < compressed.length; i += partSize) {
  const chunk = compressed.subarray(i, i + partSize);
  const filename = `render.js.gz.${String(parts.length).padStart(2, '0')}`;
  generated.set(filename, chunk);
  parts.push(sha256(chunk));
}
generated.set('bundle.json', Buffer.from(JSON.stringify({
  version: 1, size: source.length, sha256: sha256(source), parts,
}, null, 2) + '\n'));

if (check) {
  const current = (await readdir(outdir)).sort();
  const wanted = [...generated.keys()].sort();
  if (current.join('/') !== wanted.join('/')) {
    throw new Error('Generated renderer file list differs; run npm --prefix web run build');
  }
  for (const [filename, bytes] of generated) {
    if (!bytes.equals(await readFile(join(outdir, filename)))) {
      throw new Error(`Generated ${filename} differs; run npm --prefix web run build`);
    }
  }
} else {
  await rm(outdir, { recursive: true, force: true });
  await mkdir(outdir, { recursive: true });
  for (const [filename, bytes] of generated) {
    await writeFile(join(outdir, filename), bytes);
  }
}
