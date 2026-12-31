<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { ArrowUp, Circle, CircleAlert, CircleCheck, Ellipsis, Languages } from '@lucide/vue'
import { read, send, type Conversation } from './client'
import { validText, type ChatMessage } from './vault'

import { t } from './i18n'
import { settings, type Language } from './settings'
import { cached, display, key, views, toggle } from './translation/session'
import { progress, cancel } from './translation/packManager'

const props = defineProps<{ room: Conversation, online: boolean, blocked: boolean, pending?: ChatMessage }>()
const emit = defineEmits<{ sync: [], translate: [room: Conversation, m: ChatMessage, manual?: boolean, source?: Language],
  observe: [room: Conversation, m: ChatMessage, on: boolean], notice: [text: string], openSettings: [] }>()
const text = ref('')
const log = ref<HTMLElement>()
const draft = ref<ChatMessage>()
const sending = ref(false)
const messages = computed(() => {
  const m = draft.value
  if (!m) return props.room.messages
  return [...props.room.messages.filter(row => !row.mine || row.mid !== m.mid), m]
})
const canSend = computed(() => props.online && !sending.value && validText(text.value))
const floating = ref<{ m: ChatMessage, x: number, y: number }>()
const menuEl = ref<HTMLElement>()
const view = (m: ChatMessage) => views.get(key(props.room, m))
const translated = (m: ChatMessage) => view(m)?.result || cached(m)
let hold = 0
let touchOrigin: { x: number, y: number } | undefined

function closeMenu() {
  if (!floating.value) return
  floating.value = undefined
  checkVisible()
}
async function openMenu(clientX: number, clientY: number, m: ChatMessage) {
  if (m.mine) return
  clearTimeout(hold)
  floating.value = { m, x: clientX, y: clientY }
  await nextTick()
  const el = menuEl.value
  if (!el || !floating.value) return
  const pad = 8
  const x = Math.max(pad, Math.min(clientX, window.innerWidth - el.offsetWidth - pad))
  const y = Math.max(pad, Math.min(clientY, window.innerHeight - el.offsetHeight - pad))
  floating.value = { m, x, y }
}
function onContextMenu(event: MouseEvent, m: ChatMessage) {
  void openMenu(event.clientX, event.clientY, m)
}
function openFromButton(event: MouseEvent, m: ChatMessage) {
  const r = (event.currentTarget as HTMLElement).getBoundingClientRect()
  void openMenu(r.left, r.bottom + 4, m)
}
function stopHold() {
  clearTimeout(hold)
  touchOrigin = undefined
}
function moveTouch(event: TouchEvent) {
  const pt = event.touches?.[0]
  if (!pt || !touchOrigin) { stopHold(); return }
  if (Math.hypot(pt.clientX - touchOrigin.x, pt.clientY - touchOrigin.y) > 10) stopHold()
}
function touch(event: TouchEvent, m: ChatMessage) {
  clearTimeout(hold)
  const el = event.currentTarget as HTMLElement | null
  const pt = event.touches?.[0]
  let x = pt?.clientX
  let y = pt?.clientY
  if (x === undefined || y === undefined) {
    const r = el?.getBoundingClientRect()
    x = r ? r.left + Math.min(r.width / 2, 80) : window.innerWidth / 2
    y = r ? r.top + r.height / 2 : window.innerHeight / 2
  }
  touchOrigin = { x, y }
  hold = window.setTimeout(() => void openMenu(x!, y!, m), 500)
}
function onPointerDown(event: PointerEvent) {
  if (floating.value && !menuEl.value?.contains(event.target as Node)) closeMenu()
}
function onWindowKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && floating.value) closeMenu()
}
function manual(m: ChatMessage) {
  closeMenu()
  emit('translate', props.room, m, true)
}
async function copyMessage(m: ChatMessage) {
  const content = display(props.room, m)
  closeMenu()
  try {
    await navigator.clipboard.writeText(content)
    emit('notice', '已复制消息')
  } catch { emit('notice', '请选中消息手动复制') }
}
function action(m: ChatMessage) {
  if (view(m)?.status === '选择原文语言') emit('openSettings')
  else manual(m)
}
const observer = new IntersectionObserver(entries => {
  for (const entry of entries) {
    const mid = (entry.target as HTMLElement).dataset.mid
    const m = props.room.messages.find(row => !row.mine && row.mid === mid)
    if (m) emit('observe', props.room, m, entry.isIntersecting)
  }
})
const vObserve = {
  mounted(el: HTMLElement) { if (el.dataset.mid) observer.observe(el) },
  unmounted(el: HTMLElement) { observer.unobserve(el) },
}
let reading = false
let timer = 0
function checkVisible() {
  clearTimeout(timer)
  timer = window.setTimeout(async () => {
    if (reading || floating.value || document.hidden || props.blocked || !log.value || !props.online) return
    const area = log.value.getBoundingClientRect()
    const seqs = Array.from(log.value.querySelectorAll<HTMLElement>('[data-unread]'))
      .filter(el => {
        const r = el.getBoundingClientRect()
        return r.bottom > area.top && r.top < area.bottom
      }).map(el => Number(el.dataset.unread))
    if (!seqs.length) return
    reading = true
    try {
      await read(props.room, seqs)
      emit('sync')
    } catch { emit('notice', '已读状态等待同步') }
    finally { reading = false }
  }, 120)
}
function onScroll() {
  if (floating.value) floating.value = undefined
  checkVisible()
}
function bottom() {
  if (log.value) log.value.scrollTop = log.value.scrollHeight
}
watch(() => [props.room, props.blocked, props.online], async () => {
  if (props.blocked && floating.value) floating.value = undefined
  const el = log.value
  const follow = el && el.scrollHeight - el.clientHeight - el.scrollTop < 80
  if (draft.value && props.room.messages.some(m => m.mine && m.mid === draft.value?.mid)) draft.value = undefined
  await nextTick()
  if (follow) bottom()
  checkVisible()
})
onMounted(() => {
  bottom()
  checkVisible()
  document.addEventListener('visibilitychange', checkVisible)
  window.addEventListener('pointerdown', onPointerDown)
  window.addEventListener('keydown', onWindowKeydown)
  window.addEventListener('resize', closeMenu)
})
onUnmounted(() => {
  clearTimeout(timer)
  clearTimeout(hold)
  observer.disconnect()
  document.removeEventListener('visibilitychange', checkVisible)
  window.removeEventListener('pointerdown', onPointerDown)
  window.removeEventListener('keydown', onWindowKeydown)
  window.removeEventListener('resize', closeMenu)
})
async function post(retry?: ChatMessage) {
  if (!props.online || sending.value || (!retry && !canSend.value)) return
  sending.value = true
  const original = text.value
  try {
    const error = await send(props.room, original, retry?.mid, m => {
      if (!retry && text.value === original) text.value = ''
      draft.value = m
      nextTick(bottom)
    })
    if (error) emit('notice', error)
  } catch { emit('notice', draft.value ? '正在核对发送结果' : '发送中断，请检查连接和本机存储') }
  finally { sending.value = false; emit('sync') }
}
function keydown(event: KeyboardEvent) {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault()
    post()
  }
}
</script>
<template>
  <div v-if="pending" class="pack-banner">
    <Languages :size="16"/>{{ t('需要语言包') }}
    <button @click="manual(pending)">{{ t('下载') }}</button>
  </div>
  <section ref="log" class="stream" role="log" :aria-label="t('聊天记录')" @scroll="onScroll">
    <article v-observe :data-mid="!m.mine ? m.mid : undefined" v-for="m in messages" :key="String(m.mine) + m.mid" :class="{ mine: m.mine }"
      :data-unread="!m.mine && !m.seen ? m.seq : undefined">
      <div v-if="m.mine" class="bubble">{{ m.text }}</div>
      <div v-else class="bubble incoming" @contextmenu.prevent="onContextMenu($event, m)" @touchstart.passive="touch($event, m)"
        @touchmove.passive="moveTouch" @touchend="stopHold" @touchcancel="stopHold">{{ display(room, m) }}<button
          v-if="translated(m) && !view(m)?.original" class="translation-badge" :aria-label="t('译') + ' · ' + t('查看原文')"
          @click="toggle(room, m)">{{ t('译') }}</button></div>
      <div class="state">
        <time>{{ new Date(m.time).toLocaleTimeString(settings.locale,{hour:'2-digit',minute:'2-digit'}) }}</time>
        <template v-if="!m.mine">
          <button v-if="translated(m)" class="toggle" @click="toggle(room, m)">{{ t(view(m)?.original ? '查看译文' : '查看原文') }}</button>
          <template v-else-if="view(m)?.status === '下载中' && progress">
            <span>{{ t(progress.status) }} {{ progress.percent }}%</span>
            <button @click="cancel">{{ t('取消') }}</button>
          </template>
          <button v-else-if="view(m)?.status && (view(m)?.manual || view(m)?.status !== '需要语言包')"
            class="toggle" :disabled="['正在翻译…','无需翻译','此设备不支持本地翻译'].includes(view(m)!.status!)"
            @click="action(m)">{{ t(view(m)!.status!) }}</button>
          <button class="more" :aria-label="t('消息操作')" @click.stop="openFromButton($event, m)"><Ellipsis :size="16"/></button>
        </template>
        <template v-if="m.mine">
          <button v-if="m.failed" class="retry" :aria-label="t('发送失败，点击重试')" @click="post(m)"><CircleAlert :size="17" />{{ t('重试') }}</button>
          <span v-else-if="!m.seq">{{ t('确认中') }}</span>
          <CircleCheck v-else-if="m.seen" class="seen" role="img" :aria-label="t('对方已读')" :size="15" />
          <Circle v-else role="img" :aria-label="t('发送成功')" :size="14" />
        </template>
      </div>
    </article>
  </section>
  <Teleport to="body">
    <div v-if="floating" ref="menuEl" class="context-menu" :style="{ left: floating.x + 'px', top: floating.y + 'px' }">
      <button type="button" @click="manual(floating.m)">{{ t('翻译') }}</button>
      <button type="button" @click="copyMessage(floating.m)">{{ t('复制') }}</button>
    </div>
  </Teleport>
  <div class="composer">
    <textarea v-model="text" :aria-label="t('输入消息')" :placeholder="t(online ? '输入消息…' : '等待恢复连接…')" rows="1" @keydown="keydown" />
    <button class="square add" :aria-label="t('发送')" :disabled="!canSend" @click="post()"><ArrowUp /></button>
  </div>
</template>
