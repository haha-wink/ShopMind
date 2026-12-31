<script setup lang="ts">
import { nextTick, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import { fetchConversationMessages, fetchConversations, streamChat } from '../api/chat'
import { ApiError } from '../api/http'
import { useAuthStore } from '../stores/auth'
import type { ChatMessage, Citation, ConversationSummary, MessageItem, ProductCard } from '../types'

const router = useRouter()
const authStore = useAuthStore()

const messages = ref<ChatMessage[]>([])
const input = ref('')
const streaming = ref(false)
const historyLoading = ref(true)
const conversationId = ref<string | null>(null)
const historyQueue = ref<ConversationSummary[]>([])
const historyCursorId = ref<string | null>(null)
const historyExhausted = ref(false)
const loadingHistory = ref(false)
const loadedOlderConversations = ref(0)
const loadedHistoryIds = new Set<string>()
const atBottom = ref(true)
const bodyRef = ref<HTMLElement | null>(null)
const TIME_GAP_MS = 5 * 60 * 1000
const WEEKDAYS = ['日', '一', '二', '三', '四', '五', '六']
const NEW_CONVERSATION_SENTINEL = '__new__'
const HISTORY_PAGE_SIZE = 50
let pendingScrollRestore: { height: number; top: number } | null = null

function conversationStorageKey(): string {
  return `shopmind_current_conversation_${authStore.user?.id ?? 'guest'}`
}

function setConversationId(id: string | null): void {
  conversationId.value = id
  try {
    const key = conversationStorageKey()
    if (id) {
      localStorage.setItem(key, id)
    } else {
      localStorage.removeItem(key)
    }
  } catch {
    // localStorage 不可用时忽略持久化
  }
}

function parseTime(value?: string): Date | null {
  if (!value) {
    return null
  }
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

function startOfDay(date: Date): number {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime()
}

function formatConversationTime(value?: string): string {
  const date = parseTime(value)
  if (!date) {
    return ''
  }
  const now = new Date()
  const pad = (num: number) => String(num).padStart(2, '0')
  const hm = `${pad(date.getHours())}:${pad(date.getMinutes())}`
  const dayDiff = Math.round((startOfDay(now) - startOfDay(date)) / 86_400_000)
  if (dayDiff === 0) {
    return hm
  }
  if (dayDiff === 1) {
    return `昨天 ${hm}`
  }
  if (dayDiff > 1 && dayDiff < 7) {
    return `星期${WEEKDAYS[date.getDay()]} ${hm}`
  }
  // 微信风格：同年更早显示「M月D日 HH:mm」，跨年显示「YYYY年M月D日 HH:mm」
  if (date.getFullYear() === now.getFullYear()) {
    return `${date.getMonth() + 1}月${date.getDate()}日 ${hm}`
  }
  return `${date.getFullYear()}年${date.getMonth() + 1}月${date.getDate()}日 ${hm}`
}

// 微信风格：连续对话只在末尾显示时间；与下一条间隔超过 5 分钟或跨天时才显示
function isTurnTimeAnchor(index: number): boolean {
  const message = messages.value[index]
  if (!message || message.role !== 'assistant' || message.status === 'streaming') {
    return false
  }
  const current = parseTime(message.createdAt)
  if (!current) {
    return false
  }
  const next = parseTime(messages.value[index + 1]?.createdAt)
  if (!next) {
    return true
  }
  return startOfDay(current) !== startOfDay(next) || next.getTime() - current.getTime() >= TIME_GAP_MS
}

// 相邻两次展示的时间文案相同（如跨会话同一分钟）只保留一次，避免日期重复出现
function shouldShowTurnTime(message: ChatMessage, index: number): boolean {
  if (!isTurnTimeAnchor(index)) {
    return false
  }
  const label = formatConversationTime(message.createdAt)
  if (!label) {
    return false
  }
  for (let i = index - 1; i >= 0; i -= 1) {
    if (isTurnTimeAnchor(i)) {
      return formatConversationTime(messages.value[i].createdAt) !== label
    }
  }
  return true
}

const suggestions = ['退换货政策是什么？', '我昨天下的订单到哪了？', '耳机有哪些颜色？']

function scrollToBottom(): void {
  nextTick(() => {
    if (bodyRef.value) {
      bodyRef.value.scrollTop = bodyRef.value.scrollHeight
    }
  })
}

// 流式输出/新消息：仅在用户停留底部时自动跟随；上滑加载历史时保持当前视觉位置
watch(
  messages,
  () => {
    nextTick(() => {
      const el = bodyRef.value
      if (!el) {
        pendingScrollRestore = null
        return
      }
      if (pendingScrollRestore) {
        const { height, top } = pendingScrollRestore
        pendingScrollRestore = null
        el.scrollTop = el.scrollHeight - height + top
        return
      }
      if (atBottom.value) {
        el.scrollTop = el.scrollHeight
      }
    })
  },
  { deep: true },
)

function isCitationArray(value: unknown): value is Citation[] {
  return Array.isArray(value)
}

// 统一商品卡片：同一 productId 只保留一张卡片，历史平铺 SKU 卡片合并进 skus
function normalizeProductCards(value: unknown): ProductCard[] {
  if (!Array.isArray(value)) {
    return []
  }
  const merged = new Map<string, ProductCard>()
  for (const raw of value) {
    if (!raw || typeof raw !== 'object') {
      continue
    }
    const item = raw as ProductCard
    const productId = String(item.productId ?? '')
    const key = productId || `${item.name ?? ''}-${item.productUrl ?? ''}`
    let card = merged.get(key)
    if (!card) {
      card = {
        productId,
        name: String(item.name ?? ''),
        category: item.category,
        brand: item.brand,
        minPrice: item.minPrice,
        maxPrice: item.maxPrice,
        imageUrl: item.imageUrl,
        productUrl: item.productUrl,
        inStock: item.inStock,
        skus: [],
      }
      merged.set(key, card)
    }
    if (Array.isArray(item.skus) && item.skus.length > 0) {
      card.skus = item.skus.map((sku) => ({
        skuId: String(sku.skuId ?? ''),
        skuName: String(sku.skuName ?? ''),
        price: String(sku.price ?? ''),
        stockStatus: sku.stockStatus,
      }))
      card.minPrice = item.minPrice ?? card.minPrice
      card.maxPrice = item.maxPrice ?? card.maxPrice
      card.category = item.category ?? card.category
    } else if (item.skuId || item.skuName || item.price) {
      card.skus = card.skus ?? []
      card.skus.push({
        skuId: String(item.skuId ?? ''),
        skuName: String(item.skuName ?? ''),
        price: String(item.price ?? ''),
        stockStatus: item.stockStatus,
      })
      const prices = card.skus.map((sku) => Number(sku.price)).filter((price) => Number.isFinite(price))
      if (prices.length > 0) {
        card.minPrice = String(Math.min(...prices))
        card.maxPrice = String(Math.max(...prices))
      }
    }
  }
  return Array.from(merged.values())
}

function findMessage(id: string): ChatMessage | undefined {
  return messages.value.find((item) => item.id === id)
}

function historyToChatMessage(item: MessageItem, convId?: string): ChatMessage {
  return {
    id: `h-${item.messageId}`,
    role: item.role === 'user' ? 'user' : 'assistant',
    content: String(item.content ?? ''),
    status: 'done',
    finishReason: item.finishReason ?? undefined,
    citations: isCitationArray(item.citations) ? item.citations : undefined,
    products: normalizeProductCards(item.productCards),
    conversationId: convId,
    createdAt: item.createdAt ?? undefined,
  }
}

async function loadConversationMessages(targetId: string, limit = 200): Promise<MessageItem[]> {
  try {
    return await fetchConversationMessages(targetId, limit)
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) {
      return []
    }
    throw error
  }
}

async function restoreConversation(): Promise<void> {
  const storedId = localStorage.getItem(conversationStorageKey()) ?? ''
  if (storedId === NEW_CONVERSATION_SENTINEL) {
    return
  }
  try {
    let targetId = storedId
    if (targetId) {
      const items = await loadConversationMessages(targetId)
      if (items.length === 0) {
        // 存储的会话已不存在/不属于当前用户，回退到最近会话
        targetId = ''
      } else {
        setConversationId(targetId)
        messages.value = items.map((item) => historyToChatMessage(item, targetId))
        return
      }
    }
    const list = await fetchConversations(1)
    const latestId = list[0]?.conversationId ?? ''
    if (!latestId) {
      setConversationId(null)
      return
    }
    const items = await loadConversationMessages(latestId)
    if (items.length === 0) {
      setConversationId(null)
      return
    }
    setConversationId(latestId)
    messages.value = items.map((item) => historyToChatMessage(item, latestId))
    scrollToBottom()
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      authStore.logout()
      await router.push({ name: 'login' })
    }
  }
}

function resetHistoryPaging(): void {
  historyQueue.value = []
  historyCursorId.value = null
  historyExhausted.value = false
  loadedOlderConversations.value = 0
  loadedHistoryIds.clear()
  if (conversationId.value) {
    loadedHistoryIds.add(conversationId.value)
  }
}

async function ensureHistoryPage(): Promise<void> {
  if (historyQueue.value.length > 0 || historyExhausted.value) {
    return
  }
  try {
    const page = await fetchConversations(HISTORY_PAGE_SIZE, historyCursorId.value)
    if (page.length > 0) {
      historyCursorId.value = page[page.length - 1].conversationId
    }
    if (page.length < HISTORY_PAGE_SIZE) {
      historyExhausted.value = true
    }
    historyQueue.value = page.filter(
      (item) => !loadedHistoryIds.has(item.conversationId) && item.conversationId !== conversationId.value,
    )
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      authStore.logout()
      await router.push({ name: 'login' })
    }
    historyExhausted.value = true
  }
}

// 上滑加载更早对话：按会话从新到旧逐个把历史消息插到列表顶部（仅近 30 天）
async function loadOlderHistory(): Promise<void> {
  if (loadingHistory.value || historyLoading.value || streaming.value) {
    return
  }
  loadingHistory.value = true
  try {
    let target: ConversationSummary | undefined
    for (let guard = 0; guard < 4 && !target; guard += 1) {
      await ensureHistoryPage()
      const candidate = historyQueue.value.shift()
      if (!candidate) {
        break
      }
      if (loadedHistoryIds.has(candidate.conversationId) || candidate.conversationId === conversationId.value) {
        continue
      }
      target = candidate
    }
    if (!target) {
      historyExhausted.value = true
      return
    }
    const targetId = target.conversationId
    loadedHistoryIds.add(targetId)
    const items = await loadConversationMessages(targetId)
    if (items.length === 0) {
      return
    }
    const el = bodyRef.value
    if (el) {
      pendingScrollRestore = { height: el.scrollHeight, top: el.scrollTop }
    }
    const older = items.map((item) => historyToChatMessage(item, targetId))
    loadedOlderConversations.value += 1
    messages.value = [...older, ...messages.value]
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      authStore.logout()
      await router.push({ name: 'login' })
    }
  } finally {
    loadingHistory.value = false
  }
}

function onBodyScroll(): void {
  const el = bodyRef.value
  if (!el) {
    return
  }
  atBottom.value = el.scrollHeight - el.scrollTop - el.clientHeight < 80
  if (el.scrollTop <= 40 && messages.value.length > 0 && !loadingHistory.value) {
    void loadOlderHistory()
  }
}

// 当前内容不足一屏时自动补齐最近的历史对话，保证可以直接上滑查看历史
async function fillHistoryIfNeeded(): Promise<void> {
  if (!atBottom.value) {
    return
  }
  await nextTick()
  const el = bodyRef.value
  if (!el || loadingHistory.value || historyLoading.value || streaming.value || messages.value.length === 0) {
    return
  }
  let guard = 0
  while (guard < 6 && el.scrollHeight <= el.clientHeight + 40 && !historyExhausted.value) {
    await loadOlderHistory()
    await nextTick()
    guard += 1
  }
  atBottom.value = true
  el.scrollTop = el.scrollHeight
}

function bindCurrentConversation(id: string): void {
  const previous = conversationId.value
  setConversationId(id)
  if (previous !== id) {
    for (const message of messages.value) {
      if (!message.conversationId || message.conversationId === NEW_CONVERSATION_SENTINEL) {
        message.conversationId = id
      }
    }
    loadedHistoryIds.add(id)
  }
}

function startNewConversation(): void {
  if (streaming.value) {
    return
  }
  setConversationId(null)
  try {
    localStorage.setItem(conversationStorageKey(), NEW_CONVERSATION_SENTINEL)
  } catch {
    // 忽略
  }
  messages.value = []
  input.value = ''
  atBottom.value = true
  resetHistoryPaging()
  void ensureHistoryPage()
}

onMounted(async () => {
  try {
    await restoreConversation()
  } finally {
    historyLoading.value = false
    scrollToBottom()
  }
  resetHistoryPaging()
  await ensureHistoryPage()
  await fillHistoryIfNeeded()
})

async function runStream(text: string, assistantId: string, clientMessageId: string): Promise<void> {
  streaming.value = true
  try {
    await streamChat(
      {
        conversationId: conversationId.value,
        clientMessageId,
        message: text,
      },
      {
        onHeaders: (headers) => {
          if (headers.conversationId) {
            bindCurrentConversation(headers.conversationId)
          }
          const target = findMessage(assistantId)
          if (target && headers.requestId) {
            target.requestId = headers.requestId
          }
        },
        onEvent: (event, data) => {
          const target = findMessage(assistantId)
          if (!target) {
            return
          }
          switch (event) {
            case 'token':
              target.content += String(data.delta ?? '')
              break
            case 'citation':
              if (isCitationArray(data.citations)) {
                target.citations = data.citations
              }
              break
            case 'product_card': {
              const cards = normalizeProductCards(data.products)
              if (cards.length > 0) {
                target.products = cards
              }
              break
            }
            case 'tool_status':
              target.toolLabel = String(data.label ?? '')
              break
            case 'handoff':
              // 转人工仅通过正文气泡提示「已为你转接人工客服」，不额外渲染卡片
              break
            case 'done':
              target.status = 'done'
              target.finishReason = String(data.finishReason ?? 'completed')
              target.toolLabel = undefined
              if (typeof data.conversationId === 'string') {
                bindCurrentConversation(data.conversationId)
              }
              break
            case 'error':
              target.status = 'error'
              target.errorMessage = String(data.message ?? 'AI 服务暂时不可用，请重试')
              target.toolLabel = undefined
              break
            default:
              break
          }
        },
      },
    )
  } catch (error) {
    const target = findMessage(assistantId)
    if (target) {
      target.status = 'error'
      target.toolLabel = undefined
      if (error instanceof ApiError) {
        target.errorMessage = error.message
        if (error.status === 401) {
          authStore.logout()
          await router.push({ name: 'login' })
          return
        }
      } else {
        target.errorMessage = '发送失败，请稍后重试'
      }
    }
  } finally {
    const target = findMessage(assistantId)
    if (target && target.status === 'streaming') {
      // 流意外结束且没有收到 done/error
      target.status = 'error'
      target.errorMessage = target.errorMessage ?? '回复中断，请重试'
      target.toolLabel = undefined
    }
    streaming.value = false
    void fillHistoryIfNeeded()
  }
}

async function send(text?: string): Promise<void> {
  const content = (text ?? input.value).trim()
  if (!content || streaming.value || historyLoading.value) {
    return
  }
  input.value = ''
  atBottom.value = true
  const activeConversationId = conversationId.value ?? NEW_CONVERSATION_SENTINEL
  const clientMessageId = crypto.randomUUID()
  const createdAt = new Date().toISOString()
  const userMessage: ChatMessage = {
    id: `u-${clientMessageId}`,
    role: 'user',
    content,
    status: 'done',
    clientMessageId,
    conversationId: activeConversationId,
    createdAt,
  }
  const assistantMessage: ChatMessage = {
    id: `a-${clientMessageId}`,
    role: 'assistant',
    content: '',
    status: 'streaming',
    retryText: content,
    clientMessageId,
    conversationId: activeConversationId,
    createdAt,
  }
  messages.value.push(userMessage, assistantMessage)
  await runStream(content, assistantMessage.id, clientMessageId)
}

async function retry(message: ChatMessage): Promise<void> {
  if (streaming.value || !message.retryText) {
    return
  }
  const index = messages.value.findIndex((item) => item.id === message.id)
  if (index >= 0) {
    messages.value.splice(index, 1)
  }
  // 复用原 clientMessageId：后端按 (conversation_id, client_message_id) 复用已落库的用户消息，避免重试产生重复提问
  const clientMessageId = message.clientMessageId ?? crypto.randomUUID()
  atBottom.value = true
  const assistantMessage: ChatMessage = {
    id: `a-${clientMessageId}`,
    role: 'assistant',
    content: '',
    status: 'streaming',
    retryText: message.retryText,
    clientMessageId,
    conversationId: conversationId.value ?? NEW_CONVERSATION_SENTINEL,
    createdAt: new Date().toISOString(),
  }
  messages.value.push(assistantMessage)
  await runStream(message.retryText, assistantMessage.id, clientMessageId)
}

function handleLogout(): void {
  authStore.logout()
  router.push({ name: 'login' })
}

function stockLabel(status?: string): string {
  if (status === 'OUT_OF_STOCK') {
    return '缺货'
  }
  if (status === 'LOW_STOCK') {
    return '库存紧张'
  }
  return status === 'IN_STOCK' ? '有货' : ''
}

function stockClass(status?: string): string {
  if (status === 'OUT_OF_STOCK') {
    return 'out'
  }
  if (status === 'LOW_STOCK') {
    return 'low'
  }
  return 'in'
}

function priceRangeLabel(product: ProductCard): string {
  const min = product.minPrice || product.price || ''
  const max = product.maxPrice || product.price || min
  if (!min) {
    return ''
  }
  return max && max !== min ? `¥${min} ~ ¥${max}` : `¥${min}`
}

function productStockLabel(product: ProductCard): string {
  if (typeof product.inStock === 'boolean') {
    return product.inStock ? '有货' : '暂时缺货'
  }
  return stockLabel(product.stockStatus)
}

interface TextSegment {
  text: string
  isUrl: boolean
  href?: string
  bold?: boolean
}

const LINK_RE = /\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<>"'）】。，！？]+)/g
const BOLD_RE = /\*\*([^*]+)\*\*/g

function pushPlainSegment(segments: TextSegment[], text: string): void {
  if (!text) {
    return
  }
  let lastIndex = 0
  let match: RegExpExecArray | null = BOLD_RE.exec(text)
  while (match !== null) {
    if (match.index > lastIndex) {
      segments.push({ text: text.slice(lastIndex, match.index), isUrl: false })
    }
    segments.push({ text: match[1], isUrl: false, bold: true })
    lastIndex = match.index + match[0].length
    match = BOLD_RE.exec(text)
  }
  BOLD_RE.lastIndex = 0
  if (lastIndex < text.length) {
    segments.push({ text: text.slice(lastIndex), isUrl: false })
  }
}

function splitLinks(text: string): TextSegment[] {
  if (!text) {
    return []
  }
  const segments: TextSegment[] = []
  let lastIndex = 0
  let match: RegExpExecArray | null = LINK_RE.exec(text)
  while (match !== null) {
    if (match.index > lastIndex) {
      pushPlainSegment(segments, text.slice(lastIndex, match.index))
    }
    if (match[1] && match[2]) {
      segments.push({ text: match[1], isUrl: true, href: match[2] })
    } else {
      segments.push({ text: match[0], isUrl: true, href: match[0] })
    }
    lastIndex = match.index + match[0].length
    match = LINK_RE.exec(text)
  }
  LINK_RE.lastIndex = 0
  if (lastIndex < text.length) {
    pushPlainSegment(segments, text.slice(lastIndex))
  }
  return segments.length > 0 ? segments : [{ text, isUrl: false }]
}

function hideBrokenImage(event: Event): void {
  const target = event.target as HTMLImageElement | null
  if (target) {
    target.style.display = 'none'
  }
}

// 前端按用户要求不展示 RAG 参考来源与角标（citation 数据仍保留在响应/落库中用于溯源）
function displayContent(content: string): string {
  return (content || '').replace(/\s*\[\d+\]/g, '')
}
</script>

<template>
  <div class="chat-page">
    <header class="chat-header">
      <div class="brand">
        <span class="brand-dot" />
        <span class="brand-name">ShopMind 智能客服</span>
      </div>
      <div class="user-area">
        <router-link to="/products" class="catalog-link">全部商品</router-link>
        <span class="user-greeting">你好，{{ authStore.user?.nickname || authStore.user?.username || '访客' }}</span>
        <el-button size="small" :disabled="streaming || historyLoading || messages.length === 0" @click="startNewConversation">
          新对话
        </el-button>
        <el-button size="small" @click="handleLogout">退出登录</el-button>
      </div>
    </header>

    <main ref="bodyRef" class="chat-body" @scroll="onBodyScroll">
      <div v-if="loadingHistory" class="history-loading">正在加载更早的对话…</div>
      <div v-else-if="historyExhausted && loadedOlderConversations > 0 && messages.length > 0" class="history-end">
        仅展示近 30 天的历史对话
      </div>

      <div v-if="historyLoading" class="empty-tip">
        <p>正在加载历史消息…</p>
      </div>
      <div v-else-if="messages.length === 0" class="empty-tip">
        <h2>有什么可以帮您？ 👋</h2>
        <p>可以咨询商品信息、配送与售后政策，或者查询订单物流。</p>
        <div class="suggestion-row">
          <button v-for="item in suggestions" :key="item" class="suggestion" @click="send(item)">
            {{ item }}
          </button>
        </div>
      </div>

      <div v-else class="message-list">
        <template v-for="(message, index) in messages" :key="message.id">
          <div class="msg-row" :class="message.role">
            <div v-if="message.role === 'assistant'" class="msg-avatar">🤖</div>
            <div class="msg-bubble">
              <div v-if="message.toolLabel" class="tool-status">{{ message.toolLabel }}</div>
              <span class="msg-text">
                <template v-for="(segment, segIndex) in splitLinks(displayContent(message.content))" :key="segIndex">
                  <a
                    v-if="segment.isUrl"
                    :href="segment.href || segment.text"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="inline-link"
                  >{{ segment.text }}</a>
                  <strong v-else-if="segment.bold" class="inline-strong">{{ segment.text }}</strong>
                  <template v-else>{{ segment.text }}</template>
                </template>
              </span>
              <span v-if="message.status === 'streaming'" class="cursor" />

              <div v-if="message.products && message.products.length > 0" class="product-list">
                <div v-for="product in message.products" :key="product.productId || product.name" class="product-item">
                  <img v-if="product.imageUrl" :src="product.imageUrl" :alt="product.name" @error="hideBrokenImage" />
                  <div class="product-info">
                    <div class="product-name">
                      {{ product.name }}
                      <span v-if="product.category" class="product-category">{{ product.category }}</span>
                    </div>
                    <div class="product-meta">
                      {{ priceRangeLabel(product) }}
                      <span v-if="productStockLabel(product)"> · {{ productStockLabel(product) }}</span>
                    </div>
                    <div v-if="product.skus && product.skus.length" class="sku-chips">
                      <span
                        v-for="sku in product.skus"
                        :key="sku.skuId || sku.skuName"
                        class="sku-chip"
                        :class="stockClass(sku.stockStatus)"
                      >
                        {{ sku.skuName }} ¥{{ sku.price }} · {{ stockLabel(sku.stockStatus) }}
                      </span>
                    </div>
                  </div>
                  <a v-if="product.productUrl" class="product-link" :href="product.productUrl" target="_blank" rel="noopener">
                    查看商品
                  </a>
                </div>
              </div>

              <div v-if="message.status === 'error'" class="error-box">
                <span>{{ message.errorMessage || '回复失败，请重试' }}</span>
                <el-button size="small" @click="retry(message)">重试</el-button>
              </div>
            </div>
            <div v-if="message.role === 'user'" class="msg-avatar">🙂</div>
          </div>
          <div v-if="shouldShowTurnTime(message, index)" class="turn-time">
            {{ formatConversationTime(message.createdAt) }}
          </div>
        </template>
      </div>
    </main>

    <footer class="chat-footer">
      <div class="composer">
        <el-input
          v-model="input"
          type="textarea"
          :rows="2"
          resize="none"
          maxlength="2000"
          show-word-limit
          placeholder="输入您的问题，Enter 发送，Shift + Enter 换行"
          :disabled="streaming || historyLoading"
          @keydown.enter.exact.prevent="send()"
        />
        <el-button type="primary" size="large" :loading="streaming" :disabled="!input.trim() || historyLoading" @click="send()">
          发送
        </el-button>
      </div>
      <div class="composer-tip">
        <span>回答由 AI 生成，仅供参考</span>
        <span v-if="conversationId">会话 #{{ conversationId }}</span>
      </div>
    </footer>
  </div>
</template>
