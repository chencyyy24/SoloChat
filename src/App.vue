<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { ArrowLeft, Check, ChevronDown, ChevronRight, Clock3, Copy, Hash, MessageCircle,
  MessageCirclePlus, Plus, Settings, Trash2, X } from '@lucide/vue'
import { api, connect, forgetRoom, setMode, setSource, destroy, enter, login, Rejected, synchronize, type Conversation } from './client'
import Chat from './Chat.vue'
import LanguageSettings, { type SettingsSubview } from './LanguageSettings.vue'
import { settings, type Language, type Mode } from './settings'
import { t } from './i18n'
import { useTranslations, request } from './translation/session'
import { bytes, size } from './translation/packManager'

const names = ref<string[]>([])
const avatars = ref<string[]>([])
const profile = ref({ avatar: 0, alias: 0 })
const selection = ref({ ...profile.value })
const chats = ref<Conversation[]>([])
const selected = ref('')
const current = computed(() => chats.value.find(c => c.id === selected.value))
const ready = ref(false)
const online = ref(false)
const busy = ref(false)
const time = ref(Date.now())
const dialog = ref<HTMLDialogElement>()
const modalOpen = ref(false)
const panel = ref<'menu' | 'create' | 'join' | 'profile' | 'destroy' | 'settings'>('menu')
const wideQuery = window.matchMedia('(min-width: 721px)')
const wide = ref(wideQuery.matches)
const settingsPane = ref(false)
const roomSettingsOpen = ref(false)
const settingsView = ref<SettingsSubview>('root')
wideQuery.addEventListener('change', e => { wide.value = e.matches })
watch(wide, isWide => {
  if (!isWide && settingsPane.value) {
    settingsPane.value = false
    if (!modalOpen.value) void openPanel('settings', true)
  } else if (isWide && modalOpen.value && panel.value === 'settings') {
    dialog.value?.close()
    settingsPane.value = true
  }
})
const days = ref(1)
const code = ref('')
const notice = ref('')
const dialogError = ref('')
const failure = ref('')
let drift = 0
const { translate, observe, clearRoom, pending, approve } = useTranslations(chats, selected, () => Date.now() + drift)
const requestFading = ref(false)
let requestFadeTimer = 0
let requestClearTimer = 0
function clearRequestTimers() {
  clearTimeout(requestFadeTimer)
  clearTimeout(requestClearTimer)
  requestFading.value = false
}
function dismissRequest() {
  clearRequestTimers()
  request.value = undefined
}
watch(request, value => {
  clearRequestTimers()
  if (!value) return
  requestFadeTimer = window.setTimeout(() => {
    requestFading.value = true
    requestClearTimer = window.setTimeout(() => {
      if (request.value === value) request.value = undefined
      requestFading.value = false
    }, 500)
  }, 3000)
})
async function changeMode(mode: Mode) {
  const room = current.value
  if (!room || busy.value) return
  busy.value = true
  try {
    await setMode(room, mode)
    const latestRoom = chats.value.find(c => c.id === room.id)
    if (latestRoom) latestRoom.mode = mode
    channel.postMessage('sync')
  } catch { notify('同步或本地保存失败，请检查连接和存储空间') }
  finally { busy.value = false }
}
async function changeSource(source?: Language) {
  const room = current.value
  if (!room || busy.value) return
  busy.value = true
  try {
    await setSource(room, source)
    const latestRoom = chats.value.find(c => c.id === room.id)
    if (latestRoom) latestRoom.source = source
    channel.postMessage('sync')
  } catch { notify('同步或本地保存失败，请检查连接和存储空间') }
  finally { busy.value = false }
}
let connected = false
let refreshTask: Promise<void> | undefined
let repeat = false
const ended = new Set<string>()
let toastTimer: number
const channel = new BroadcastChannel('solo-events')
const latest = (c: Conversation) => c.messages.at(-1)?.time ?? c.created
const unread = (c: Conversation) => c.messages.filter(m => !m.mine && !m.seen).length
const avatar = (i: number) => avatars.value[i]
const name = (i: number) => names.value[i]
function remaining(end: number) {
  const s = Math.max(0, Math.ceil((end - time.value) / 1000))
  const minutes = String(Math.floor(s / 60) % 60).padStart(2, '0')
  if (s < 3600) return minutes + ':' + String(s % 60).padStart(2, '0')
  const d = Math.floor(s / 86400)
  return (d ? d + ' ' + t('天') + ' ' : '') + Math.floor(s / 3600) % 24 + ' ' + t('小时') + ' ' + minutes + ' ' + t('分')
}
function notify(text: string) {
  notice.value = text
  clearTimeout(toastTimer)
  toastTimer = window.setTimeout(() => notice.value = '', 3500)
}
function remove(id: string) {
  clearRoom(id)
  const room = chats.value.find(c => c.id === id)
  if (room && (ended.has(id) || time.value >= room.expires)) void forgetRoom(room.publicKey).catch(() => {})
  if (selected.value === id) {
    selected.value = ''
    roomSettingsOpen.value = false
    if (panel.value === 'destroy') dialog.value?.close()
  }
  chats.value = chats.value.filter(c => c.id !== id)
}
function active(c: Conversation) {
  return !ended.has(c.id) && time.value < (c.peer ? c.expires : c.joinUntil)
}
async function refreshLoop() {
  do {
    repeat = false
    try {
      const state = await synchronize()
      drift = state.time - Date.now()
      time.value = state.time
      profile.value = state.profile
      chats.value = state.chats.filter(active).sort((a, b) => latest(b) - latest(a))
      if (selected.value && !current.value) remove(selected.value)
      ready.value = true
      online.value = connected
      failure.value = ''
    } catch (e) {
      online.value = false
      if (e instanceof Rejected && e.status === 401) {
        chats.value = []
        ready.value = false
      }
      failure.value = e instanceof Error ? e.message : '同步失败'
    }
  } while (repeat)
}
function refresh() {
  if (refreshTask) repeat = true
  else refreshTask = refreshLoop().finally(() => refreshTask = undefined)
  return refreshTask
}
onMounted(async () => {
  try {
    if (!navigator.locks || !crypto.subtle) throw Error('请使用支持安全存储的浏览器打开本机地址')
    await login()
    const assets = await api('/profile/assets')
    names.value = assets.names
    avatars.value = assets.avatars
    channel.onmessage = ({ data }) => {
      if (data?.ended) { ended.add(data.ended); remove(data.ended) }
      refresh()
    }
    connect((event, room) => {
      if (event === 'offline') {
        connected = online.value = false
        return
      }
      if (event === 'open') connected = true
      if (room && ['room_expired', 'room_destroyed'].includes(event)) {
        channel.postMessage({ ended: room })
        ended.add(room)
        remove(room)
      }
      refresh()
    })
    await refresh()
    window.addEventListener('online', refresh)
    window.addEventListener('offline', () => online.value = false)
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) refresh()
    })
    setInterval(() => {
      time.value = Date.now() + drift
      for (const c of chats.value) {
        if (time.value >= (c.peer ? c.expires : c.joinUntil)) {
          remove(c.id)
          refresh()
        }
      }
    }, 1000)
    setInterval(() => {
      if (!online.value || chats.value.some(c => c.problem)) refresh()
    }, 5000)
    setInterval(refresh, 30000)
  } catch (e) { failure.value = (e as Error).message }
})

async function openPanel(kind: typeof panel.value, keepSubview = false) {
  if (kind === 'settings' && !keepSubview) settingsView.value = 'root'
  panel.value = kind
  selection.value = { ...profile.value }
  code.value = dialogError.value = ''
  days.value = 1
  await nextTick()
  dialog.value?.showModal()
  modalOpen.value = true
  dialog.value?.querySelector('input')?.focus()
}
function openSettings() {
  if (wide.value) {
    if (settingsPane.value) settingsPane.value = false
    else {
      settingsView.value = 'root'
      roomSettingsOpen.value = false
      settingsPane.value = true
    }
    return
  }
  void openPanel('settings')
}
async function confirm() {
  if (busy.value || panel.value === 'settings') return
  busy.value = true
  dialogError.value = ''
  let target = ''
  try {
    if (panel.value === 'profile') await api('/profile', selection.value, 'PATCH')
    else if (panel.value === 'destroy' && selected.value) {
      const id = selected.value
      await destroy(id)
      ended.add(id)
      channel.postMessage({ ended: id })
      remove(id)
    } else if (panel.value === 'create' || panel.value === 'join') {
      target = await enter(panel.value === 'create' ? days.value : code.value)
    }
    dialog.value?.close()
    channel.postMessage('sync')
    await refresh()
    if (target) {
      selected.value = target
      settingsPane.value = false
    }
  } catch (e) {
    dialogError.value = (e as Error).message
    refresh()
  } finally { busy.value = false }
}
async function copy() {
  try {
    await navigator.clipboard.writeText(current.value!.code!)
    notify('已复制通讯号码')
  } catch { notify('请选中号码手动复制') }
}
function reload() { location.reload() }
function filterCode(event: Event) {
  const input = event.target as HTMLInputElement
  input.value = input.value.replace(/\D/g, '')
  code.value = input.value
}
watch(selected, () => { notice.value = ''; roomSettingsOpen.value = false })
</script>

<template>
  <div v-if="!ready" class="center loading">
    <b>SoloChat</b><p>{{ t(failure || '正在连接…') }}</p>
    <button v-if="failure" class="primary" @click="reload">{{ t('重新连接') }}</button>
  </div>
  <div v-else class="shell" :class="{ active: current, empty: !chats.length }">
    <aside>
      <header>
        <button class="profile" :aria-label="t('更换头像和代称')" @click="openPanel('profile')">
          <span class="avatar">{{ avatar(profile.avatar) }}</span>
          {{ name(profile.alias) }} <ChevronDown :size="16" />
        </button>
        <button class="icon gear" :aria-label="t('设置')" :aria-pressed="wide ? settingsPane : undefined" @click="openSettings"><Settings :size="21" /></button>
        <button class="square add" :aria-label="t('新建或加入聊天')" @click="openPanel('menu')"><Plus /></button>
      </header>
      <div class="list-title"><h2>{{ t('消息') }}</h2></div>
      <div class="list">
        <button v-for="c in chats" :key="c.id" class="row" :aria-current="!settingsPane && c.id === selected ? 'true' : undefined"
          @click="selected = c.id; settingsPane = false">
          <span v-if="c.peer" class="avatar">{{ avatar(c.peer.avatar) }}</span>
          <span v-else class="avatar waiting"><Clock3 :size="21" /></span>
          <span class="summary">
            <strong>{{ c.peer ? name(c.peer.alias) : t('等待加入') }}</strong>
            <small>{{ c.peer ? (c.messages.at(-1)?.text || t(c.problem || '已建立安全会话')) :
              t('通讯号码') + ' ' + (c.code || t('不可用')) }}</small>
          </span>
          <span class="side">
            <time>{{ c.peer ? new Date(latest(c)).toLocaleTimeString(settings.locale, {hour:'2-digit',minute:'2-digit'}) : remaining(c.joinUntil) }}</time>
            <b v-if="unread(c)" class="badge">{{ unread(c) }}</b>
          </span>
        </button>
        <div v-if="!chats.length" class="empty-list"><MessageCircle :size="30" /><p>{{ t('暂无消息') }}</p></div>
      </div>
    </aside>
    <main v-if="settingsPane" class="settings-main">
      <LanguageSettings inline v-model:subview="settingsView" @close="settingsPane = false" />
    </main>
    <main v-if="current" v-show="!settingsPane" :key="current.id" class="chat-main" :class="{ 'room-open': roomSettingsOpen }">
      <div class="chat-stage" :inert="roomSettingsOpen || undefined">
        <header class="chat-header">
          <button class="icon" :aria-label="t('返回消息列表')" @click="selected = ''"><ArrowLeft /></button>
          <span v-if="current.peer" class="avatar">{{ avatar(current.peer.avatar) }}</span>
          <div>
            <strong>{{ current.peer ? name(current.peer.alias) : t('等待加入') }}</strong>
            <small>{{ t('聊天剩余') }} {{ remaining(current.expires) }}</small>
          </div>
          <button v-if="current.peer" class="icon gear" :aria-label="t('会话设置')" @click="roomSettingsOpen = true"><Settings :size="20" /></button>
          <button class="icon trash" :aria-label="t('销毁聊天')" :title="t('销毁聊天')" @click="openPanel('destroy')"><Trash2 :size="20" /></button>
        </header>
        <p v-if="current.problem" class="error">{{ t(current.problem) }}</p>
        <div v-if="!current.peer" class="center invitation">
          <span class="round"><Hash :size="28" /></span>
          <strong class="code">{{ current.code || t('号码不可用') }}</strong>
          <button v-if="current.code" class="primary" @click="copy"><Copy :size="17" />{{ t('复制号码') }}</button>
          <small><Clock3 :size="15" />{{ t('号码剩余') }} {{ remaining(current.joinUntil) }}</small>
        </div>
        <Chat v-else :room="current" :online="online && !current.problem" :blocked="modalOpen || settingsPane || roomSettingsOpen" :pending="pending"
          @translate="translate" @observe="observe" @open-settings="roomSettingsOpen = true"
          @sync="refresh" @notice="notify" />
      </div>
      <Transition name="room-slide">
        <section v-if="roomSettingsOpen && current.peer" class="room-settings-card" :aria-label="t('会话设置')" :inert="!roomSettingsOpen || undefined">
          <LanguageSettings inline room :mode="current.mode" :source="current.source"
            @change="changeMode" @change-source="changeSource" @close="roomSettingsOpen = false" />
        </section>
      </Transition>
    </main>
    <main v-else-if="!settingsPane" class="center welcome" :class="{ populated: chats.length }">
      <!-- 保留双人气泡标志，黑白轮廓与收发消息的方向相呼应。 -->
      <svg class="art" viewBox="0 0 168 124" aria-hidden="true" fill="none" stroke-linejoin="round" stroke-linecap="round">
        <g transform="rotate(-10 58 51)">
          <path fill="currentColor" d="M49 13h19a39 37 0 0 1 0 74H49a46 46 0 0 1-9-1L18 97l4-20C-3 56 10 13 49 13Z"/>
          <g stroke="white"><path stroke-width="5" d="M40 45v4m32-4v4"/><path stroke-width="3.5" d="M49 53q7 11 14 0"/></g>
        </g>
        <g transform="rotate(9 112 78)" stroke="currentColor">
          <path stroke-width="3.5" fill="white" d="M104 46h15c33 0 47 35 24 55l4 15-19-9-9 1h-15a33 31 0 0 1 0-62Z"/>
          <path stroke-width="4.5" d="M99 73v3m26-3v3"/><path stroke-width="3" d="M106 79q6 9 12 0"/>
        </g>
        <path fill="currentColor" d="M127 4q1 13 13 14-12 1-13 14-1-13-13-14 12-1 13-14M56 94q1 9 10 10-9 1-10 10-1-9-10-10 9-1 10-10"/>
      </svg>
      <h1>SoloChat</h1>
      <div class="actions">
        <button class="primary" @click="openPanel('create')"><MessageCirclePlus :size="19" />{{ t('创建聊天') }}</button>
        <button class="secondary" @click="openPanel('join')"><Hash :size="19" />{{ t('加入聊天') }}</button>
      </div>
    </main>
    <div v-if="(!online || notice) && !request" class="toast" role="status">{{ t(!online ? '连接中断，正在重新连接…' : notice) }}</div>
    <div v-if="request" class="top-float" :class="{ fading: requestFading }" role="status" aria-live="polite">
      <div class="top-float-info">
        <strong id="pack-title">{{ t('未下载目标语言包') }}</strong>
        <small>{{ request.list.map(p => p.slice(0,2) + ' → ' + p.slice(2)).join(' · ') }} · {{ size(bytes(request.list)) }}</small>
      </div>
      <div class="top-float-actions">
        <button type="button" class="primary top-float-btn" @click="clearRequestTimers(); approve()">{{ t('下载并翻译') }}</button>
        <button type="button" class="icon top-float-close" :aria-label="t('取消')" @click="dismissRequest"><X :size="16" /></button>
      </div>
    </div>
    <dialog ref="dialog" aria-labelledby="dialog-title" @close="modalOpen = false" @cancel="busy && $event.preventDefault()">
      <form @submit.prevent="confirm">
        <button type="button" class="icon close" :aria-label="t('关闭')" :disabled="busy" @click="dialog?.close()"><X :size="20" /></button>
        <LanguageSettings v-if="panel === 'settings'" :key="panel + String(modalOpen)"
          v-model:subview="settingsView" />
        <h2 v-else id="dialog-title">{{ t({menu:'新聊天',create:'创建聊天',join:'加入聊天',profile:'个人资料',destroy:'销毁聊天？'}[panel]) }}</h2>
        <template v-if="panel === 'menu'">
          <button type="button" class="secondary full" @click="openPanel('create')"><MessageCirclePlus />{{ t('创建聊天') }}<ChevronRight :size="18" /></button>
          <button type="button" class="secondary full" @click="openPanel('join')"><Hash />{{ t('加入聊天') }}<ChevronRight :size="18" /></button>
        </template>
        <template v-if="panel === 'create'">
          <div class="choices">
            <button v-for="n in [1,3,7]" type="button" :aria-pressed="days === n" @click="days = n">{{ n }} {{ t('天') }}</button>
          </div>
          <small>{{ t('10 分钟内无人加入，聊天将自动销毁。') }}</small>
        </template>
        <template v-if="panel === 'join'">
          <label for="code">{{ t('输入对方分享的 6 位通讯号码') }}</label>
          <input id="code" inputmode="numeric" autocomplete="off" maxlength="6" placeholder="000000"
            :value="code" @input="filterCode" />
        </template>
        <template v-if="panel === 'profile'">
          <p>{{ t('头像') }}</p>
          <div class="choices avatars">
            <button v-for="(a,i) in avatars" type="button" :aria-pressed="i === selection.avatar" @click="selection.avatar = i">{{ a }}</button>
          </div>
          <p>{{ t('代称') }}</p>
          <div class="choices names">
            <button v-for="(n,i) in names" type="button" :aria-pressed="i === selection.alias" @click="selection.alias = i">{{ n }}</button>
          </div>
        </template>
        <p v-if="panel === 'destroy'">{{ t('销毁后，双方均无法在 SoloChat 中继续聊天或找回本房间消息。') }}</p>
        <p v-if="dialogError" role="alert" class="error">{{ t(dialogError) }}</p>
        <div v-if="panel !== 'menu' && panel !== 'settings'" class="actions">
          <button v-if="panel === 'destroy'" type="button" class="secondary" :disabled="busy" @click="dialog?.close()">{{ t('取消') }}</button>
          <button class="primary" :class="{ danger: panel === 'destroy' }" :disabled="busy || !online || (panel === 'join' && code.length !== 6)">
            <Check v-if="panel === 'profile'" :size="18" />{{ t(busy ? '处理中…' : { profile:'保存', create:'生成通讯号码', join:'确认加入', destroy:'确认销毁' }[panel]) }}
          </button>
        </div>
      </form>
    </dialog>
  </div>
</template>
