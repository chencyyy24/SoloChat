import { openDB, type DBSchema } from 'idb'
import wasmURL from '@browsermt/bergamot-translator/worker/bergamot-translator-worker.wasm?url'
import manifest from './manifest.json'
import type { Language } from '../settings'

export type Pair = keyof typeof manifest
export const pairs = Object.keys(manifest) as Pair[]
export const runtime = { hash: '95a2b58dd6773bf1b3f345d71f9149928b9f75f4ec9c9064c0b3e42c298671b2', size: 5174294 }
export type FileSpec = typeof runtime
export const url = (file: FileSpec) => file.hash === runtime.hash ? wasmURL : '/models/' + file.hash
export const spec = (pair: Pair): { version: string, files: Record<string, FileSpec> } => manifest[pair]
export const code = (lang: Language) => lang === 'zh-CN' ? 'zh' : lang
export function route(from: Language, to: Language): Pair[] {
  if (from === to) return []
  return [from !== 'en' && code(from) + 'en', to !== 'en' && 'en' + code(to)].filter(Boolean) as Pair[]
}
export function resources(list: Pair[]) {
  const files = list.flatMap(p => Object.values(spec(p).files))
  if (list.length) files.unshift(runtime)
  return Array.from(new Map(files.map(f => [f.hash, f])).values())
}
export const revision = 'bergamot-0.4.9-1/' + pairs.map(p => p + spec(p).version).join('/')
export type Installed = { version: string, hashes: string[] }
interface Models extends DBSchema {
  files: { key: string, value: ArrayBuffer }
  installed: { key: Pair, value: Installed }
}
let opening: ReturnType<typeof openDB<Models>> | undefined
export function database() {
  return opening ??= openDB<Models>('solo-models', 1, { upgrade(db) {
    db.createObjectStore('files')
    db.createObjectStore('installed')
  } })
}
export async function verify(file: FileSpec, data?: ArrayBuffer) {
  if (data?.byteLength !== file.size) return false
  const hash = await crypto.subtle.digest('SHA-256', data)
  return [...new Uint8Array(hash)].map(n => n.toString(16).padStart(2, '0')).join('') === file.hash
}
export async function buffer(file: FileSpec) {
  const db = await database()
  const data = await db.get('files', file.hash)
  if (!data || !await verify(file, data)) {
    await db.delete('files', file.hash)
    throw Error('缓存未完成')
  }
  return data
}
