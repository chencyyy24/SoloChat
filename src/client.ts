import type { Language, Mode } from './settings'
import type { Translation } from './vault'
import { forget, bind, decrypt, encrypt, generate, load, prune, save, type History,
  type Room, type Profile, type ChatMessage } from './vault'

export type Conversation = Room & { mode?: Mode, source?: Language, messages: ChatMessage[], code?: string, problem?: string }
type Snapshot = { id: string, time: number, profile: Profile, rooms: Room[] }
type Delivery = { mid: string, seq: number, accepted: number, mine: number,
  seen: number | null, received: number | null, payload: string }
type Result = { seq?: number, accepted?: number, seen?: number, error?: string, failed?: boolean }
const lock = <T>(fn: () => Promise<T>) => navigator.locks.request('solo-sync', fn)
const base = (id: string) => '/rooms/' + id

export class Rejected extends Error {
  constructor(message: string, public status: number) { super(message) }
}

export async function api(path: string, body?: unknown, method = body ? 'POST' : 'GET', timeout = 10000) {
  const res = await fetch('/api' + path, {
    method, body: body ? JSON.stringify(body) : undefined,
    headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(timeout),
  })
  if (res.status >= 500) throw Error('服务暂时不可用')
  const data = await res.json()
  if (!res.ok) throw new Rejected(data.error, res.status)
  return data
}

export const login = () => lock(() => api('/token', {}))

export function enter(value: number | string) {
  return lock(async () => {
    const { publicKey: key, history } = await generate()
    const data = typeof value === 'number'
      ? await api('/rooms', { key, days: value })
      : await api('/rooms/join', { key, code: value })
    history.roomId = data.id
    if (data.code) history.code = data.code
    await save(key, history)
    return data.id as string
  })
}

export const destroy = (id: string) => lock(() => api(base(id), undefined, 'DELETE'))

let socket: WebSocket
const callbacks = new Map<string, (r: Result) => void>()
export function connect(changed: (event: string, room?: string) => void) {
  let backoff = 500
  let stopped = false
  let lastPong = Date.now()
  function open() {
    if (stopped) return
    socket = new WebSocket((location.protocol === 'https:' ? 'wss://' : 'ws://') + location.host + '/ws')
    socket.onopen = () => {
      backoff = 500
      lastPong = Date.now()
      changed('open')
    }
    socket.onmessage = event => {
      const msg = JSON.parse(event.data)
      if (msg.v !== 1) return
      if (msg.event === 'pong') lastPong = Date.now()
      else if (msg.event === 'ack') callbacks.get(msg.attempt)?.(msg)
      else changed(msg.event, msg.room)
    }
    socket.onclose = () => {
      changed('offline')
      if (!stopped) setTimeout(open, backoff)
      backoff = Math.min(15000, backoff * 2)
    }
  }
  open()
  const timer = setInterval(() => {
    if (socket.readyState !== WebSocket.OPEN) return
    if (Date.now() - lastPong > 65000) socket.close()
    else socket.send('ping')
  }, 25000)
  return () => { stopped = true; clearInterval(timer); socket.close() }
}

function applyResult(m: ChatMessage, result: Result) {
  if (result.seq) {
    m.seq = result.seq
    m.time = result.accepted!
    m.seen = !!result.seen
    delete m.payload
    delete m.attempt
    delete m.failed
  } else if (result.failed) m.failed = true
}

async function reconcile(id: string, m: ChatMessage) {
  const result = await api(base(id) + '/cancel', { mid: m.mid, attempt: m.attempt })
  applyResult(m, result)
}

async function submit(id: string, m: ChatMessage): Promise<Result> {
  const mid = m.mid, attempt = m.attempt!
  const end = performance.now() + 5000
  const result = await api(base(id) + '/prepare', { mid, attempt }, 'POST', 5000)
  if (result.seq) return result
  const left = end - performance.now()
  if (left <= 0 || socket.readyState !== WebSocket.OPEN) return {}
  try {
    return await new Promise<Result>(resolve => {
      const timeout = setTimeout(() => resolve({}), left)
      callbacks.set(attempt, result => { clearTimeout(timeout); resolve(result) })
      socket.send(JSON.stringify({ v: 1, event: 'message', room: id, mid, attempt, payload: m.payload }))
    })
  } finally {
    callbacks.delete(attempt)
  }
}

export function send(room: Room, text: string, retry?: string, preview?: (m: ChatMessage) => void) {
  return lock(async () => {
    if (socket?.readyState !== WebSocket.OPEN) throw Error('连接中断，请恢复后再发送')
    const history = await load(room.publicKey)
    await bind(room, history)
    let message = history.messages.find(m => m.mine && m.mid === retry)
    if (retry && !message?.failed) return
    if (!message) {
      const mid = crypto.randomUUID()
      message = { mid, text, mine: true, time: Date.now(), payload: await encrypt(room, history, mid, text) }
      history.messages.push(message)
    }
    message.attempt = crypto.randomUUID()
    message.failed = false
    await save(room.publicKey, history)
    preview?.({ ...message })
    let result: Result = {}
    try {
      result = await submit(room.id, message)
    } catch (e) {
      if (e instanceof Rejected) result.error = e.message
    }
    // 只有权威对账能将不确定状态转为失败，离线时保留待确认记录。
    if (result.seq) applyResult(message, result)
    else await reconcile(room.id, message)
    await save(room.publicKey, history)
    return result.error
  })
}

async function pages(id: string, collection: string) {
  const rows: Delivery[] = []
  let cursor = 0
  while (true) {
    const page: Delivery[] = await api(base(id) + '/' + collection + '?cursor=' + cursor)
    rows.push(...page)
    if (page.length < 100) return rows
    cursor = page[page.length - 1].seq
  }
}

function receipt(id: string, message: ChatMessage, read: boolean) {
  return api(base(id) + '/receipt', { seq: message.seq, mid: message.mid, read })
}

async function syncRoom(room: Room, history: History) {
  await bind(room, history)
  if (!room.peer) return
  const previous = JSON.stringify(history.messages)
  const outgoing = new Map(history.messages.filter(m => m.mine).map(m => [m.mid, m]))
  const incoming = new Map(history.messages.filter(m => !m.mine).map(m => [m.mid, m]))
  let problem = ''
  for (const m of outgoing.values()) {
    if (!m.seq && !m.failed) await reconcile(room.id, m)
  }
  for (const row of await pages(room.id, 'deliveries')) {
    const m = (row.mine ? outgoing : incoming).get(row.mid)
    if (!m) {
      if (row.mine || row.received) problem = '部分本机历史已丢失，无法找回'
      continue
    }
    if (row.mine) applyResult(m, { ...row, seen: row.seen ?? undefined })
    else if (row.seen) { m.seen = true; delete m.readPending }
  }
  const confirmed: ChatMessage[] = []
  for (const row of await pages(room.id, 'pending')) {
    let m = incoming.get(row.mid)
    if (!m) {
      try {
        const text = await decrypt(room, history, row.mid, row.payload)
        m = { mid: row.mid, text, time: row.accepted, mine: false, seq: row.seq }
        incoming.set(row.mid, m)
        history.messages.push(m)
      } catch {
        problem = '有消息未通过解密或签名校验，已保留待接收状态'
        continue
      }
    }
    if (m.seq === row.seq) confirmed.push(m)
  }
  history.messages.sort((a, b) => (a.seq ?? Infinity) - (b.seq ?? Infinity))
  if (previous !== JSON.stringify(history.messages)) await save(room.publicKey, history)
  // 必须等整个事务完成；重复投递只补 ACK，不增加消息和未读。
  try {
    for (const m of confirmed) await receipt(room.id, m, false)
    for (const m of incoming.values()) {
      if (m.readPending) await receipt(room.id, m, true)
    }
  } catch (e) {
    if (e instanceof Rejected && e.status === 404) throw e
    return '消息已保存在本机，等待同步回执'
  }
  return problem
}

export function synchronize() {
  return lock(async () => {
    const snapshot: Snapshot = await api('/conversations')
    const fetched = performance.now()
    await prune(snapshot.rooms.map(r => r.publicKey))
    const chats: Conversation[] = []
    for (const room of snapshot.rooms) {
      let history: History | undefined
      try {
        history = await load(room.publicKey)
        const problem = await syncRoom(room, history)
        chats.push({ ...room, mode: history.mode, source: history.source, messages: history.messages, code: history.code, problem })
      } catch (e) {
        if (e instanceof Rejected && e.status === 404) continue
        if (e instanceof Rejected) throw e
        // 写入失败时只展示最后一次持久化的历史，不展示尚未提交的内存副本。
        const saved = await load(room.publicKey).catch(() => undefined)
        const sameRoom = saved?.roomId === room.id
        const changed = saved?.peerKey && saved.peerKey !== room.peerKey
        let problem = history ? '同步或本地保存失败，请检查连接和存储空间' : '本机密钥或历史不可用，无法找回'
        if (changed || (saved?.roomId && !sameRoom)) problem = '聊天密钥发生变化，已暂停收发'
        chats.push({ ...room, mode: sameRoom ? saved?.mode : undefined, source: sameRoom ? saved?.source : undefined, messages: sameRoom && !changed ? saved.messages : [], problem })
      }
    }
    snapshot.time += performance.now() - fetched
    return { ...snapshot, chats }
  })
}

export function read(room: Room, seqs: number[]) {
  return lock(async () => {
    const history = await load(room.publicKey)
    const visible = history.messages.filter(m => !m.mine && !m.seen && seqs.includes(m.seq!))
    if (!visible.length) return
    for (const m of visible) { m.seen = true; m.readPending = true }
    await save(room.publicKey, history)
    for (const m of visible) await receipt(room.id, m, true)
  })
}

// 仅在短暂读写本机历史时与收发互斥，下载和推理永远不占用聊天锁。
export function setMode(room: Room, mode: Mode) {
  return lock(async () => {
    const history = await load(room.publicKey)
    if (history.roomId !== room.id) return
    history.mode = mode
    await save(room.publicKey, history)
  })
}
export function setSource(room: Room, source?: Language) {
  return lock(async () => {
    const history = await load(room.publicKey)
    if (history.roomId !== room.id) return
    history.source = source
    await save(room.publicKey, history)
  })
}
export function localTranslation(room: Room, mid: string, target: Language, valid: () => boolean, result?: Translation) {
  return lock(async () => {
    if (!valid()) return
    const history = await load(room.publicKey)
    if (history.roomId !== room.id || !valid()) return
    const m = history.messages.find(m => !m.mine && m.mid === mid)
    if (!m) return
    if (result) {
      m.translations ??= {}
      m.translations[target] = result
      await save(room.publicKey, history)
    }
    return m.translations?.[target]
  })
}
export function forgetRoom(publicKey: string) {
  return lock(() => forget(publicKey))
}
