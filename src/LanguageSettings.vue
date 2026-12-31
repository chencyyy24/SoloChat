<script setup lang="ts">
import { computed, onUnmounted, ref } from 'vue'
import { ArrowLeft, ChevronRight, Check, Copy, Download, ExternalLink, Info, Languages, Mail, Trash2, X } from '@lucide/vue'
import { settings, names, locales, languages, type Mode, type Language } from './settings'
import { siteConfig } from './config'
import { t } from './i18n'
import { route, spec, type Pair } from './translation/models'
import { bytes, cancel, install, progress, ready, removePack, size, status, totalSize, unsupported, working } from './translation/packManager'

export type SettingsSubview = 'root' | 'packs' | 'project' | 'contact'

const props = defineProps<{ room?: boolean, mode?: Mode, source?: Language, inline?: boolean, subview?: SettingsSubview }>()
const emit = defineEmits<{ change: [mode: Mode], changeSource: [source: Language | undefined], close: [], 'update:subview': [value: SettingsSubview] }>()
const localView = ref<SettingsSubview>('root')
const view = computed({
  get: () => props.subview ?? localView.value,
  set: value => {
    localView.value = value
    emit('update:subview', value)
  },
})
const confirm = ref<Pair[]>()
const copiedKey = ref('')
let copyTimer = 0
onUnmounted(() => clearTimeout(copyTimer))

const titles: Record<SettingsSubview, string> = {
  root: '设置',
  packs: '离线语言包',
  project: '项目地址',
  contact: '联系作者',
}
const heading = computed(() => t(props.room ? '会话设置' : titles[view.value]))
const groups = languages.filter(lang => lang !== 'en').map(lang => ({
  lang, list: [...route(lang, 'en'), ...route('en', lang)],
}))
function name(lang: Language) {
  return new Intl.DisplayNames([settings.locale], { type: 'language' }).of(lang === 'zh-CN' ? 'zh' : lang)
}
const modes = ['inherit', 'on', 'off'] as const
const labels = { inherit: '跟随全局', on: '开启', off: '停用' }
const active = (list: Pair[]) => working() && progress.value?.list.some(p => list.includes(p))
function back() {
  view.value = 'root'
  confirm.value = undefined
}
function onSourceChange(event: Event) {
  const val = (event.target as HTMLSelectElement).value as Language | ''
  emit('changeSource', val || undefined)
}
async function start() {
  const list = confirm.value
  confirm.value = undefined
  if (list) await install([...list])
}
function safeHref(raw?: string) {
  if (!raw) return undefined
  return /^(https?:\/\/|mailto:)/i.test(raw.trim()) ? raw.trim() : undefined
}
async function copyValue(id: string, value: string) {
  try {
    await navigator.clipboard.writeText(value)
    copiedKey.value = id
    clearTimeout(copyTimer)
    copyTimer = window.setTimeout(() => {
      if (copiedKey.value === id) copiedKey.value = ''
    }, 2000)
  } catch { /* 剪贴板不可用时可直接长按或选中文本复制 */ }
}
</script>
<template>
  <header v-if="props.inline" class="chat-header settings-header">
    <button v-if="props.room" class="icon" type="button" :aria-label="t('返回聊天')" @click="emit('close')"><ArrowLeft :size="20"/></button>
    <button v-else-if="view !== 'root'" class="icon" type="button" :aria-label="t('返回设置')" @click="back"><ArrowLeft :size="20"/></button>
    <h2 class="settings-pane-title">{{ heading }}</h2>
    <button class="icon pane-close" type="button" :aria-label="t('关闭')" @click="emit('close')"><X :size="20"/></button>
  </header>
  <h2 v-else id="dialog-title" class="settings-title">
    <button v-if="!props.room && view !== 'root'" class="icon" type="button" :aria-label="t('返回设置')" @click="back"><ArrowLeft :size="20"/></button>
    {{ heading }}
  </h2>
  <div :class="props.inline ? 'settings-body' : undefined">
    <div :class="props.inline ? 'settings-content' : undefined">
      <template v-if="props.room">
        <div class="section-label first-section">{{ t('自动翻译') }}</div>
        <button v-for="item in modes" :key="item" type="button" class="setting-row" :aria-pressed="(mode || 'inherit') === item"
          @click="emit('change', item)">
          {{ t(labels[item]) }} {{ item === 'inherit' ? ' · ' + t(settings.auto ? '开启' : '停用') : '' }}
          <Check v-if="(mode || 'inherit') === item" :size="18"/>
        </button>
        <div class="section-label"><Languages :size="16"/>{{ t('翻译设置') }}</div>
        <div class="setting-row"><span id="source-label">{{ t('原文语言') }}</span>
          <select id="room-source" :value="props.source || ''" aria-labelledby="source-label" @change="onSourceChange">
            <option value="">{{ t('自动识别') }}</option>
            <option v-for="lang in languages" :key="lang" :value="lang">{{ names[lang] }}</option>
          </select>
        </div>
        <div class="setting-row"><span id="room-target-label">{{ t('翻译目标语言') }}</span>
          <select id="room-target" v-model="settings.target" aria-labelledby="room-target-label">
            <option value="follow">{{ t('跟随界面语言') }}</option>
            <option v-for="lang in languages" :key="lang" :value="lang">{{ names[lang] }}</option>
          </select>
        </div>
      </template>
      <template v-else-if="view === 'root'">
        <div class="setting-row"><span id="locale-label">{{ t('界面语言') }}</span>
          <select v-model="settings.locale" id="locale" aria-labelledby="locale-label">
            <option v-for="lang in locales" :key="lang" :value="lang">{{ names[lang] }}</option>
          </select>
        </div>
        <div class="section-label"><Languages :size="16"/>{{ t('翻译') }}</div>
        <button class="setting-row" type="button" role="switch" :aria-checked="settings.auto" @click="settings.auto = !settings.auto">
          {{ t('全局自动翻译') }}<span class="switch"></span>
        </button>
        <div class="setting-row"><span id="target-label">{{ t('翻译目标语言') }}</span>
          <select v-model="settings.target" id="target" aria-labelledby="target-label">
            <option value="follow">{{ t('跟随界面语言') }}</option>
            <option v-for="lang in languages" :key="lang" :value="lang">{{ names[lang] }}</option>
          </select>
        </div>
        <button class="setting-row" type="button" @click="view = 'packs'">{{ t('离线语言包') }}<ChevronRight :size="18"/></button>
        <div class="section-label"><Info :size="16"/>{{ t('关于') }}</div>
        <button class="setting-row" type="button" @click="view = 'project'">{{ t('项目地址') }}<ChevronRight :size="18"/></button>
        <button class="setting-row" type="button" @click="view = 'contact'">{{ t('联系作者') }}<ChevronRight :size="18"/></button>
      </template>
      <template v-else-if="view === 'packs'">
        <small>{{ t('非英语之间经英语中转。下载量已扣除共享文件。') }}</small>
        <div v-for="{lang, list} in groups" :key="lang" class="pack">
          <div class="setting-row">
            <div>
              <strong>{{ name(lang) }} ↔ {{ name('en') }}</strong>
              <small>{{ t(locales.some(l => l === lang) ? '内置' : '扩展') }} · {{ t(status(list)) }}
                <template v-if="active(list)"> {{ progress?.percent }}%</template>
                <template v-else-if="!unsupported"> · {{ size(ready(list) ? totalSize(list) : bytes(list)) }}</template>
              </small>
            </div>
            <button v-if="active(list)" class="icon" type="button" :aria-label="t('取消')" @click="cancel"><X :size="18"/></button>
            <template v-else-if="!unsupported">
              <button v-if="!ready(list)" type="button" class="pack-action" :disabled="working()" @click="confirm = list">
                <Download :size="15"/>{{ t(status(list) === '更新可用' ? '更新' : status(list) === '缓存未完成' ? '继续' : status(list) === '未准备' ? '下载' : '重试') }}
              </button>
              <button v-if="(lang === 'es' || lang === 'fr') && status(list) !== '未准备'" type="button" class="icon"
                :aria-label="t('删除') + ' ' + name(lang)" :disabled="working()" @click="removePack(list)"><Trash2 :size="17"/></button>
              <Check v-else-if="ready(list)" :size="18"/>
            </template>
          </div>
          <details>
            <summary>{{ list.map(p => p.slice(0,2) + ' → ' + p.slice(2)).join(' / ') }}</summary>
            <small v-for="p in list" :key="p">{{ p.slice(0,2) }} → {{ p.slice(2) }} · v{{ spec(p).version }} · {{ t(status([p])) }} · {{ size(totalSize([p])) }}</small>
          </details>
          <div v-if="confirm?.[0] === list[0]" class="inline-confirm">
            <p>{{ t('下载离线语言包？') }} {{ size(bytes(list)) }}</p>
            <div class="actions">
              <button type="button" class="secondary" @click="confirm = undefined">{{ t('取消') }}</button>
              <button type="button" class="primary" @click="start">{{ t('下载') }}</button>
            </div>
          </div>
        </div>
      </template>
      <template v-else-if="view === 'project'">
        <div v-for="(item, i) in siteConfig.projectLinks" :key="i" class="pack info-item">
          <div class="setting-row">
            <div class="info-meta">
              <strong>{{ t(item.label, true) }}</strong>
              <small class="info-value">{{ item.url }}</small>
            </div>
            <div class="info-actions">
              <button type="button" class="icon" :aria-label="t(copiedKey === 'p' + i ? '已复制' : '复制') + ' ' + t(item.label, true)"
                @click="copyValue('p' + i, item.url)">
                <Check v-if="copiedKey === 'p' + i" :size="17"/>
                <Copy v-else :size="17"/>
              </button>
              <a v-if="safeHref(item.url)" class="pack-action" :href="safeHref(item.url)" target="_blank" rel="noopener noreferrer">
                <ExternalLink :size="14"/>{{ t('打开') }}
              </a>
            </div>
          </div>
        </div>
      </template>
      <template v-else-if="view === 'contact'">
        <div v-for="(item, i) in siteConfig.contacts" :key="i" class="pack info-item">
          <div class="setting-row">
            <div class="info-meta">
              <strong>{{ t(item.label, true) }}</strong>
              <small class="info-value">{{ item.value }}</small>
            </div>
            <div class="info-actions">
              <button type="button" class="icon" :aria-label="t(copiedKey === 'c' + i ? '已复制' : '复制') + ' ' + t(item.label, true)"
                @click="copyValue('c' + i, item.value)">
                <Check v-if="copiedKey === 'c' + i" :size="17"/>
                <Copy v-else :size="17"/>
              </button>
              <a v-if="safeHref(item.href)" class="pack-action" :href="safeHref(item.href)"
                :target="safeHref(item.href)?.startsWith('mailto:') ? undefined : '_blank'"
                :rel="safeHref(item.href)?.startsWith('mailto:') ? undefined : 'noopener noreferrer'">
                <Mail v-if="safeHref(item.href)?.startsWith('mailto:')" :size="14"/>
                <ExternalLink v-else :size="14"/>{{ t('打开') }}
              </a>
            </div>
          </div>
        </div>
      </template>
    </div>
  </div>
</template>
