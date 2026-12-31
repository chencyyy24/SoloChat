import { computed, reactive, ref, watch, type Ref } from 'vue'
import { localTranslation, type Conversation } from '../client'
import type { ChatMessage, Translation } from '../vault'
import { enabled, target, type Language } from '../settings'
import { analyze } from './detection'
import { infer, retire } from './engine'
import { revision, route, type Pair } from './models'
import { initialized, install, ready, refreshPacks, progress, working, unsupported } from './packManager'

type View = { status?: string, original?: boolean, result?: Translation, manual?: boolean, list?: Pair[] }
type Request = { room: string, mid: string, source?: Language, list: Pair[], target: Language }
export const views = reactive(new Map<string, View>())
export const request = ref<Request>()
export const key = (room: Conversation, m: ChatMessage) => room.id + '/' + m.mid
export function cached(m: ChatMessage) {
  const item = m.translations?.[target.value]
  return item?.revision === revision ? item : undefined
}
export function display(room: Conversation, m: ChatMessage) {
  const view = views.get(key(room, m))
  const result = view?.result ?? cached(m)
  return result && !(view?.original ?? false) ? result.text : m.text
}
export function toggle(room: Conversation, m: ChatMessage) {
  const id = key(room, m)
  const view = views.get(id)
  views.set(id, { ...view, original: !view?.original })
}
export function useTranslations(chats: Ref<Conversation[]>, selected: Ref<string>, now: () => number) {
  const jobs = new Map<string, AbortController>()
  const modes = new Map<string, boolean>()
  const visible = new Set<string>()
  const lookup = (id: string) => chats.value.find(c => c.id === id)
  function stop(id: string) {
    jobs.get(id)?.abort()
    jobs.delete(id)
    views.delete(id)
  }
  function clearRoom(room: string) {
    for (const id of views.keys()) if (id.startsWith(room + '/')) stop(id)
    for (const id of visible) if (id.startsWith(room + '/')) visible.delete(id)
    if (request.value?.room === room) request.value = undefined
    modes.delete(room)
    sources.delete(room)
    retire()
  }

  async function translate(room: Conversation, m: ChatMessage, manual = true, source?: Language) {
    if (m.mine || !room.peer || room.expires <= now()) return
    const chosenSource = source ?? room.source
    const id = key(room, m)
    const dest = target.value
    const old = views.get(id)
    const existing = old?.result ?? cached(m)
    if (!manual && (old || existing)) return
    if (chosenSource === dest) {
      stop(id)
      views.set(id, { original: true, result: existing, manual, status: '无需翻译' })
      return
    }
    if (existing && (!chosenSource || chosenSource === existing.source)) {
      views.set(id, { result: existing, manual })
      return
    }
    if (jobs.has(id) && !chosenSource) return
    stop(id)
    const controller = new AbortController()
    const signal = controller.signal
    const valid = () => !signal.aborted && target.value === dest && room.expires > now() &&
      !!lookup(room.id) && (manual || enabled(lookup(room.id)?.mode))
    const view = reactive<View>({ manual, status: '正在翻译…' })
    views.set(id, view)
    jobs.set(id, controller)
    try {
      const { pieces, needed, unknown } = analyze(m.text, dest, chosenSource)
      if (!needed) {
        view.status = unknown ? '选择原文语言' : manual ? '无需翻译' : undefined
        return
      }
      const list = [...new Set(pieces.flatMap(p => p.source ? route(p.source, dest) : []))]
      await initialized
      if (!valid()) return
      if (list.length && unsupported.value) { view.status = '此设备不支持本地翻译'; return }
      if (!ready(list)) {
        view.status = '需要语言包'
        view.list = list
        if (manual) request.value = { room: room.id, mid: m.mid, list, source: chosenSource, target: dest }
        return
      }
      // 同源多个标签页同时看到一条消息时，后取得锁的一方直接使用加密缓存。
      await navigator.locks.request('solo-translation/' + id + '/' + dest, { signal }, async () => {
        const found = await localTranslation(room, m.mid, dest, valid)
        if (!valid()) return
        let result = found
        if (found?.revision !== revision || (chosenSource && found.source !== chosenSource)) {
          const text = await infer(pieces, dest, signal)
          if (!valid()) return
          if (text === m.text) { view.status = manual ? '无需翻译' : undefined; return }
          result = await localTranslation(room, m.mid, dest, valid, { text, revision, source: chosenSource })
        }
        if (!valid()) return
        view.status = undefined
        view.result = result
        // 切换目标再切回来时，立即使用当前快照的译文，不等待下一次网络同步。
        const current = lookup(room.id)?.messages.find(row => !row.mine && row.mid === m.mid)
        if (current && result) {
          current.translations ??= {}
          current.translations[dest] = result
        }
      })
    } catch {
      if (valid()) {
        view.status = '翻译失败，点击重试'
        await refreshPacks()
      }
    } finally {
      if (jobs.get(id) === controller) jobs.delete(id)
    }
  }

  function observe(room: Conversation, m: ChatMessage, on: boolean) {
    const id = key(room, m)
    if (!on) { visible.delete(id); return }
    visible.add(id)
    if (enabled(room.mode)) void translate(room, m, false)
  }
  const sources = new Map<string, Language | undefined>()
  function schedule() {
    for (const id of modes.keys()) if (!lookup(id)) clearRoom(id)
    for (const room of chats.value) {
      const auto = enabled(room.mode)
      const previous = modes.get(room.id)
      const sourceChanged = sources.has(room.id) && sources.get(room.id) !== room.source
      modes.set(room.id, auto)
      sources.set(room.id, room.source)
      for (const m of room.messages) {
        if (m.mine) continue
        const id = key(room, m)
        const view = views.get(id)
        if (sourceChanged) stop(id)
        if (!auto && previous && !view?.manual) {
          stop(id)
          if (view?.result || cached(m)) views.set(id, { result: view?.result, original: true })
        }
        if (!auto) continue
        if (previous === false && view?.original && !view.manual) views.delete(id)
        if (!m.seen || visible.has(id)) void translate(room, m, false)
      }
    }
  }
  watch([chats, () => chats.value.map(c => `${enabled(c.mode)}:${c.source ?? ''}`)], schedule)
  watch(target, () => {
    request.value = undefined
    for (const id of views.keys()) stop(id)
    schedule()
  }, { flush: 'sync' })
  watch(selected, () => { visible.clear(); request.value = undefined })
  const pending = computed(() => {
    if (working()) return
    const room = lookup(selected.value)
    return room?.messages.find(m => views.get(key(room, m))?.status === '需要语言包' && !views.get(key(room, m))?.manual)
  })
  async function approve() {
    const r = request.value
    request.value = undefined
    if (!r) return
    // 下载只持有任务标识。结束后重新查找房间，避免长时间保留已销毁房间的明文快照。
    const id = r.room + '/' + r.mid
    const view = views.get(id)
    if (!view) return
    view.status = '下载中'
    const ok = await install([...r.list]).catch(() => false)
    const room = lookup(r.room)
    const m = room?.messages.find(m => !m.mine && m.mid === r.mid)
    if (r.target !== target.value || !room || !m || views.get(id) !== view) return
    if (ok) await translate(room, m, true, r.source)
    else view.status = progress.value?.status === '空间不足' ? '空间不足' :
      progress.value ? '翻译失败，点击重试' : '需要语言包'
  }
  watch(() => [...views].filter(([,v]) => v.status === '需要语言包' && !v.manual && v.list && ready(v.list)), entries => {
    for (const [id] of entries) {
      const [rid, mid] = id.split('/')
      const room = lookup(rid)
      const m = room?.messages.find(x => !x.mine && x.mid === mid)
      if (room && m && enabled(room.mode)) { stop(id); void translate(room, m, false) }
    }
  })
  return { translate, observe, clearRoom, pending, approve }
}
