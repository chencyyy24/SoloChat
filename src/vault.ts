import type { Language, Mode } from './settings'
import { openDB, type DBSchema } from 'idb'
import * as pgp from 'openpgp'

export type Profile = { avatar: number, alias: number }
export type Room = {
  id: string, created: number, expires: number, joinUntil: number, seq: number,
  peer: Profile | null, publicKey: string, peerKey: string | null
}
export type Translation = { text: string, revision: string, source?: Language }
export type ChatMessage = {
  translations?: Partial<Record<Language, Translation>>
  mid: string, text: string, mine: boolean, time: number, seq?: number, seen?: boolean,
  attempt?: string, payload?: string, failed?: boolean, readPending?: boolean
}
export type History = {
  mode?: Mode, source?: Language
  key: string, roomId?: string, peerKey?: string, code?: string, messages: ChatMessage[]
}
type RecordData = { key: CryptoKey, iv: Uint8Array<ArrayBuffer>, data: ArrayBuffer }
interface Vault extends DBSchema {
  chats: { key: string, value: RecordData }
}
const vault = openDB<Vault>('solo-v1', 1, { upgrade(db) { db.createObjectStore('chats') } })
const encoder = new TextEncoder()
const config = { v6Keys: true, aeadProtect: true, maxDecompressedMessageSize: 16384 }
const encode = (value: Uint8Array) => btoa(String.fromCharCode(...value))
const decode = (value: string) => Uint8Array.from(atob(value), c => c.charCodeAt(0))

// 以本端公钥索引，创建/加入请求发出前就保存私钥，响应丢失后仍能匹配。
export async function generate() {
  const pair = await pgp.generateKey({
    type: 'curve25519', userIDs: [{ name: 'SoloChat' }], format: 'binary', config,
  })
  const publicKey = encode(pair.publicKey)
  const history: History = { key: encode(pair.privateKey), messages: [] }
  await save(publicKey, history)
  return { publicKey, history }
}

export async function save(id: string, history: History) {
  const db = await vault
  const previous = await db.get('chats', id)
  const key = previous?.key ?? await crypto.subtle.generateKey(
    { name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt'])
  const iv = crypto.getRandomValues(new Uint8Array(12))
  const data = await crypto.subtle.encrypt({ name: 'AES-GCM', iv, additionalData: encoder.encode(id) },
    key, encoder.encode(JSON.stringify(history)))
  const tx = db.transaction('chats', 'readwrite', { durability: 'strict' })
  await Promise.all([tx.store.put({ key, iv, data }, id), tx.done])
}

export async function load(id: string): Promise<History> {
  const row = await (await vault).get('chats', id)
  if (!row) throw Error('本机密钥已丢失，无法找回这段聊天')
  const bytes = await crypto.subtle.decrypt({
    name: 'AES-GCM', iv: row.iv, additionalData: encoder.encode(id),
  }, row.key, row.data)
  return JSON.parse(new TextDecoder().decode(bytes))
}

export async function prune(active: string[]) {
  const db = await vault
  for (const id of await db.getAllKeys('chats')) {
    if (!active.includes(id)) await db.delete('chats', id)
  }
}

export async function bind(room: Room, history: History) {
  if (history.roomId && history.roomId !== room.id) throw Error('密钥不属于当前聊天')
  if (!room.peerKey) return
  if (history.peerKey && history.peerKey !== room.peerKey) throw Error('对方公钥发生变化，已暂停聊天')
  const key = await pgp.readKey({ binaryKey: decode(room.peerKey) })
  if (key.isPrivate() || key.getFingerprint() === (await pgp.readKey({
    binaryKey: decode(room.publicKey),
  })).getFingerprint()) throw Error('无法验证公钥')
  await key.getEncryptionKey()
  if (!history.peerKey || history.code || !history.roomId) {
    history.roomId = room.id
    history.peerKey = room.peerKey
    delete history.code
    await save(room.publicKey, history)
  }
}

export function validText(text: string) {
  return typeof text === 'string' && !!text.trim() && Array.from(text).length <= 2000
}

export async function encrypt(room: Room, history: History, mid: string, text: string) {
  if (!validText(text) || !history.peerKey) throw Error('消息为空、过长或加密尚未就绪')
  const body = JSON.stringify({ room: room.id, mid, text })
  const bytes = await pgp.encrypt({
    message: await pgp.createMessage({ text: body }), format: 'binary', config,
    encryptionKeys: await pgp.readKey({ binaryKey: decode(history.peerKey) }),
    signingKeys: await pgp.readPrivateKey({ binaryKey: decode(history.key) }),
  })
  return encode(bytes)
}

export async function decrypt(room: Room, history: History, mid: string, payload: string) {
  const { data, signatures } = await pgp.decrypt({
    message: await pgp.readMessage({ binaryMessage: decode(payload) }),
    verificationKeys: await pgp.readKey({ binaryKey: decode(history.peerKey!) }),
    decryptionKeys: await pgp.readPrivateKey({ binaryKey: decode(history.key) }),
    expectSigned: true, config,
  })
  await signatures[0].verified
  const body = JSON.parse(data)
  if (body.mid !== mid || body.room !== room.id || !validText(body.text)) throw Error('消息校验失败')
  return body.text as string
}

export async function forget(publicKey: string) {
  await (await vault).delete('chats', publicKey)
}
