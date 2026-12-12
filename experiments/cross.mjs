// Independent decoder from pugc-editor. The version and exact file digests are pinned in bootstrap.py.
import { readFile, writeFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import assert from 'node:assert/strict'

const [modulePath, dir] = process.argv.slice(2)
const {clientCodec} = await import(pathToFileURL(resolve(modulePath)))
const tests = JSON.parse(await readFile(join(dir, 'inputs.json'), 'utf8'))
for (const [name, path] of tests) {
  const ref = JSON.parse(await readFile(join(dir, name + '.json'), 'utf8'))
  const {json, fileInfo} = await clientCodec.decode(await readFile(path), path)
  assert.equal(fileInfo.version, 3)
  assert.equal(fileInfo.markerValid, true)
  // JSON normalizes -0. Numeric equality is checked on the Python side as well.
  assert.deepStrictEqual(JSON.parse(JSON.stringify(json)), JSON.parse(JSON.stringify(ref)))
  await writeFile(join(dir, name + '.pugc'), await clientCodec.encode(ref, name + '.pugc', 3))
}
console.log(tests.length, 'decoded in JS, headers verified, encoded in JS')
