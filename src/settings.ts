import { computed, reactive, watch } from 'vue'

export const locales = ['zh-CN', 'en', 'ja', 'ko'] as const
export const languages = [...locales, 'es', 'fr'] as const
export type Locale = typeof locales[number]
export type Language = typeof languages[number]
export type Mode = 'inherit' | 'on' | 'off'
export const names = { 'zh-CN': '简体中文', en: 'English', ja: '日本語', ko: '한국어', es: 'Español', fr: 'Français' }
type Settings = { locale: Locale, target: Language | 'follow', auto: boolean }
const key = 'solo-language-v1'
function load(): Settings {
  try {
    const data = JSON.parse(localStorage.getItem(key) || '{}')
    return {
      locale: locales.includes(data.locale) ? data.locale : 'zh-CN',
      target: languages.includes(data.target) ? data.target : 'follow',
      auto: data.auto === true,
    }
  } catch { return { locale: 'zh-CN', target: 'follow', auto: false } }
}
export const settings = reactive(load())
export const target = computed(() => settings.target === 'follow' ? settings.locale : settings.target)
export function enabled(mode: Mode = 'inherit') {
  return mode === 'inherit' ? settings.auto : mode === 'on'
}
watch(settings, () => {
  try { localStorage.setItem(key, JSON.stringify(settings)) } catch { /* 本次页面仍可使用 */ }
})
window.addEventListener('storage', e => {
  if (e.key === key) Object.assign(settings, load())
})
