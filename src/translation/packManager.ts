import { ref, shallowRef } from 'vue'
import { checkModel, retire } from './engine'
import { database, pairs, resources, runtime, spec, url, verify, type FileSpec, type Installed, type Pair } from './models'

const files = shallowRef(new Set<string>())
const installed = shallowRef(new Map<Pair, Installed>())
export const unsupported = ref(typeof Worker === 'undefined' || typeof WebAssembly === 'undefined' ||
  typeof AbortSignal.any !== 'function' || !navigator.locks || !crypto.subtle || typeof indexedDB === 'undefined')
type Progress = { list: Pair[], status: string, percent: number, id: string }
export const progress = ref<Progress>()
const channel = new BroadcastChannel('solo-packs')
let controller: AbortController | undefined
const running = (p?: Progress) => p && ['下载中','校验中'].includes(p.status)
export const working = () => !!running(progress.value)
export const totalSize = (list: Pair[]) => resources(list).reduce((n, f) => n + f.size, 0)
export const size = (bytes: number) => (bytes / 1e6).toFixed(1) + ' MB'
const missing = (list: Pair[]) => resources(list).filter(f => !files.value.has(f.hash))
export const bytes = (list: Pair[]) => missing(list).reduce((n, f) => n + f.size, 0)
export function ready(list: Pair[]) {
  return list.every(p => installed.value.get(p)?.version === spec(p).version) && !missing(list).length
}
export function status(list: Pair[]) {
  if (unsupported.value) return '此设备不支持本地翻译'
  const p = progress.value
  if (p && p.list.some(x => list.includes(x)) && (running(p) || !ready(list))) return p.status
  if (ready(list)) return '已就绪'
  if (list.some(x => installed.value.has(x) && installed.value.get(x)?.version !== spec(x).version)) return '更新可用'
  if (list.some(x => installed.value.has(x)) ||
      resources(list).some(f => f.hash !== runtime.hash && files.value.has(f.hash))) return '缓存未完成'
  return '未准备'
}
export async function refreshPacks() {
  if (unsupported.value) return
  try {
    const db = await database()
    const tx = db.transaction(['files','installed'])
    const store = tx.objectStore('installed')
    const [keys, items, hashes] = await Promise.all([store.getAllKeys(), store.getAll(), tx.objectStore('files').getAllKeys()])
    installed.value = new Map(keys.map((k, i) => [k, items[i]]))
    files.value = new Set(hashes)
  } catch { unsupported.value = true }
}
export const initialized = refreshPacks()
channel.onmessage = ({data}) => {
  if (data.cancel) {
    if (data.cancel === progress.value?.id) controller?.abort()
  } else if (data.progress) progress.value = data.progress
  else {
    progress.value = undefined
    if (data.removed) retire()
    void refreshPacks()
  }
}
export function cancel() {
  controller?.abort()
  channel.postMessage({ cancel: progress.value?.id })
}
async function download(file: FileSpec, signal: AbortSignal, report: (n: number) => void) {
  const response = await fetch(url(file), { signal: AbortSignal.any([signal, AbortSignal.timeout(180000)]), credentials: 'omit', redirect: 'error', mode: 'same-origin', referrerPolicy: 'no-referrer' })
  if (!response.ok || !response.body) throw Error()
  const reader = response.body.getReader()
  const data = new Uint8Array(file.size)
  let offset = 0
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    data.set(value, offset)
    offset += value.byteLength
    report(value.byteLength)
  }
  if (offset !== file.size || !await verify(file, data.buffer)) throw Error()
  signal.throwIfAborted()
  await (await database()).put('files', data.buffer, file.hash)
}
export async function install(list: Pair[]) {
  if (unsupported.value) return false
  return navigator.locks.request('solo-model-install', async () => {
    await refreshPacks()
    if (ready(list)) return true
    const id = crypto.randomUUID()
    controller = new AbortController()
    const { signal } = controller
    const total = bytes(list)
    let received = 0
    function update(status: string, percent: number) {
      progress.value = { list, status, percent, id }
      channel.postMessage({ progress: { list: [...list], status, percent, id } })
    }
    try {
      update('下载中', 0)
      const estimate = await navigator.storage?.estimate?.()
      if (estimate?.quota && estimate.quota - (estimate.usage ?? 0) < total) throw new DOMException('', 'QuotaExceededError')
      for (const file of missing(list)) {
        await download(file, signal, n => {
          received += n
          const percent = Math.floor(100 * received / total)
          if (percent !== progress.value?.percent) update('下载中', percent)
        })
      }
      update('校验中', 100)
      for (const p of list) {
        await checkModel(p, signal)
        signal.throwIfAborted()
      }
      // 新版全部可读后再切换索引，取消时保留已经校验过的文件供续载。
      const db = await database()
      signal.throwIfAborted()
      const tx = db.transaction(['installed', 'files'], 'readwrite')
      const retained = new Set([...resources(pairs).map(f => f.hash), ...pairs.filter(p => !list.includes(p))
        .flatMap(p => installed.value.get(p)?.hashes ?? [])])
      for (const p of list) {
        await tx.objectStore('installed').put({ version: spec(p).version, hashes: resources([p]).map(f => f.hash) }, p)
        for (const hash of installed.value.get(p)?.hashes ?? []) {
          if (!retained.has(hash)) await tx.objectStore('files').delete(hash)
        }
      }
      await tx.done
      return true
    } catch (e) {
      if (!signal.aborted) update(e instanceof DOMException && e.name === 'QuotaExceededError' ? '空间不足' : '下载或校验失败', 0)
      return false
    } finally {
      controller = undefined
      if (running(progress.value)) progress.value = undefined
      await refreshPacks()
      channel.postMessage({ changed: true })
    }
  })
}
export async function removePack(list: Pair[]) {
  await navigator.locks.request('solo-model-install', async () => {
    await refreshPacks()
    const db = await database()
    const hashes = (p: Pair) => [...(installed.value.get(p)?.hashes ?? []), ...resources([p]).map(f => f.hash)]
    const keep = new Set(pairs.filter(p => !list.includes(p)).flatMap(hashes))
    const tx = db.transaction(['installed', 'files'], 'readwrite')
    for (const p of list) {
      await tx.objectStore('installed').delete(p)
      for (const hash of hashes(p)) if (!keep.has(hash)) await tx.objectStore('files').delete(hash)
    }
    await tx.done
    retire()
    progress.value = undefined
    await refreshPacks()
    channel.postMessage({ removed: true })
  })
}
