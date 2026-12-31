import { detectAll } from 'tinyld/light'
import type { Language } from '../settings'

const phrases: Record<string, Record<Language, string>> = {
  ok: { 'zh-CN': '好的', en: 'OK', ja: 'わかりました', ko: '알겠어요', fr: 'D’accord', es: 'Vale' },
  hi: { 'zh-CN': '你好', en: 'Hi', ja: 'こんにちは', ko: '안녕하세요', fr: 'Bonjour', es: 'Hola' },
  yes: { 'zh-CN': '是的', en: 'Yes', ja: 'はい', ko: '네', fr: 'Oui', es: 'Sí' },
  no: { 'zh-CN': '不', en: 'No', ja: 'いいえ', ko: '아니요', fr: 'Non', es: 'No' },
}

function detect(text: string): Language | undefined {
  if (/[\p{Script=Hiragana}\p{Script=Katakana}]/u.test(text)) return 'ja'
  if (/\p{Script=Hangul}/u.test(text)) return 'ko'
  if (/\p{Script=Han}/u.test(text)) return 'zh-CN'
  if (/\b(ok|hi|yes|no|hello|thanks|hey|please|goodbye|tomorrow|today|your|the|you|how|morning|weather)\b/i.test(text)) return 'en'
  if (/\b(hola|gracias|español|buenos|adiós)\b|[¿¡]/i.test(text)) return 'es'
  if (/\b(bonjour|merci|salut|bonsoir|vous|français)\b/i.test(text)) return 'fr'
  const [first, next] = detectAll(text)
  if (!first || first.accuracy < 0.07 || (next && first.accuracy < 1.25 * next.accuracy)) return
  if (first.lang === 'en' || first.lang === 'es' || first.lang === 'fr') return first.lang
}

export type Piece = { text: string, source?: Language, result?: string }
export function analyze(text: string, target: Language, specified?: Language) {
  const pieces: Piece[] = []
  let unknown = false
  // 保留链接、数字、表情组合、换行，混合输入分别处理拉丁文字和东亚文字。
  const chunks = text.match(/https?:\/\/[^\s]+|[\p{Script=Latin}\p{M}]+(?:[ '\u2019-]+[\p{Script=Latin}\p{M}]+)*|[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}ー]+(?: +[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}ー]+)*|[^\p{L}]+|\p{L}+/gu) ?? []
  const latin = chunks.filter(x => /^\p{Script=Latin}/u.test(x) && !/^https?:\/\//.test(x)).join(' ')
  const common = latin ? detect(latin) : undefined
  const japanese = /[\p{Script=Hiragana}\p{Script=Katakana}]/u.test(text)
  for (const part of chunks) {
    const piece: Piece = { text: part }
    pieces.push(piece)
    if (!/\p{L}/u.test(part) || /^https?:\/\//.test(part)) continue
    const phrase = Object.hasOwn(phrases, part.toLowerCase()) && (!specified || specified === 'en')
    const source = specified ?? (phrase ? 'en' : /^\p{Script=Latin}/u.test(part) ? common :
      japanese && /\p{Script=Han}/u.test(part) ? 'ja' : detect(part))
    if (!source) { unknown = true; continue }
    if (source === target) continue
    if (phrase) piece.result = phrases[part.toLowerCase()][target]
    else piece.source = source
  }
  // 同语言的分句合并交给模型，避免逐词翻译和重复句号。保护数字、表情及网址。
  const merged: Piece[] = []
  for (const piece of pieces) {
    const previous = merged.at(-1)
    if (previous?.source && previous.source === piece.source) {
      previous.text += piece.text
    } else if (previous?.source && !piece.source && !piece.result && /^[，。！？、；：,.!?:;…]/.test(piece.text)) {
      const marks = piece.text.match(/^[，。！？、；：,.!?:;…]+/)![0]
      previous.text += marks
      const rest = piece.text.slice(marks.length)
      if (rest) merged.push({ text: rest })
    } else merged.push(piece)
  }
  return { pieces: merged, unknown, needed: merged.some(p => p.source || p.result) }
}
