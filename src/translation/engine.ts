import driver from '@browsermt/bergamot-translator/worker/translator-worker.js?raw'
import glue from '@browsermt/bergamot-translator/worker/bergamot-translator-worker.js?raw'
import { buffer, route, runtime, spec, type Pair } from './models'
import type { Language } from '../settings'
import type { Piece } from './detection'

// Worker 代码只来自构建时固定的 npm 依赖。将包内的两处网络加载替换为内嵌脚本和已校验的本地 WASM。
// Emscripten 的全局导出依赖经典脚本的 this，不能在 class 方法的严格模式下内联。
const source = 'function boot(Module) {\nModule.print = Module.printErr = () => {};\n' + glue + '\n}\n' + driver
  .replace("await self.fetch(new URL('./bergamot-translator-worker.wasm', self.location))",
    "new Response(this.options.wasm, {headers:{'Content-Type':'application/wasm'}})")
  .replace("self.importScripts('bergamot-translator-worker.js');", 'boot(self.Module);')
let worker: Worker | undefined
let loaded: Pair | undefined
let timer: number
let serial = Promise.resolve()
let active: AbortSignal | undefined
let counter = 0
function release() {
  worker?.terminate()
  worker = loaded = undefined
}
export function retire() {
  if (!active) release()
  else serial.then(release)
}

function call<T>(name: string, args: unknown[], transfer: Transferable[] = []) {
  const signal = active!
  signal.throwIfAborted()
  return new Promise<T>((resolve, reject) => {
    const w = worker!
    const timeout = window.setTimeout(fail, 60000)
    function clear() {
      clearTimeout(timeout)
      signal.removeEventListener('abort', fail)
      w.onerror = w.onmessage = null
    }
    function fail() {
      clear()
      release()
      reject(Error('推理中断'))
    }
    signal.addEventListener('abort', fail, { once: true })
    w.onerror = fail
    w.onmessage = ({ data }) => {
      if (data.error) return fail()
      clear()
      resolve(data.result)
    }
    try { w.postMessage({ id: ++counter, name, args }, transfer) }
    catch { fail() }
  })
}

// 单模型串行队列。中转按方向分两次推理，避免同时驻留两套权重。
function queue<T>(signal: AbortSignal, task: () => Promise<T>) {
  const result = serial.then(async () => {
    signal.throwIfAborted()
    active = signal
    clearTimeout(timer)
    try { return await task() }
    catch (e) { release(); throw e }
    finally {
      active = undefined
      timer = window.setTimeout(release, 60000)
    }
  })
  serial = result.then(() => {}, () => {})
  return result
}
const direction = (p: Pair) => ({ from: p.slice(0, 2), to: p.slice(2) })
async function load(pair: Pair) {
  if (loaded === pair) return
  release()
  const wasm = await buffer(runtime)
  active!.throwIfAborted()
  const url = URL.createObjectURL(new Blob([source], { type: 'text/javascript' }))
  try { worker = new Worker(url) } finally { URL.revokeObjectURL(url) }
  await call('initialize', [{ wasm, cacheSize: 0 }], [wasm])
  const files: Record<string, ArrayBuffer> = {}
  for (const [key, file] of Object.entries(spec(pair).files)) {
    active!.throwIfAborted()
    files[key] = await buffer(file)
  }
  const { model, lex, vocab, srcvocab, trgvocab } = files
  await call('loadTranslationModel', [direction(pair), {
    model, shortlist: lex, vocabs: vocab ? [vocab] : [srcvocab, trgvocab],
  }], Object.values(files))
  loaded = pair
}
export const checkModel = (pair: Pair, signal: AbortSignal) => queue(signal, () => load(pair))

export function infer(pieces: Piece[], target: Language, signal: AbortSignal) {
  return queue(signal, async () => {
    const sources = new Set(pieces.flatMap(p => p.source ? [p.source] : []))
    for (const lang of sources) {
      const group = pieces.filter(p => p.source === lang)
      const chunks = group.map(p => p.text.match(/.{1,100}/gu)!)
      let values = chunks.flat()
      for (const pair of route(lang, target)) {
        await load(pair)
        const output: string[] = []
        for (let i = 0; i < values.length; i += 12) {
          const texts = values.slice(i, i + 12).map(text => ({ text, html: false, qualityScores: false }))
          const results = await call<{ target: { text: string } }[]>('translate', [{ models: [direction(pair)], texts }])
          for (const r of results) {
            if (!r.target.text.trim()) throw Error('空译文')
            output.push(r.target.text.trim())
          }
        }
        values = output
      }
      group.forEach((p, i) => p.result = values.splice(0, chunks[i].length).join(''))
    }
    return pieces.map(p => p.result ?? p.text).join('')
  })
}
