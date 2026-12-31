export interface UserInfo {
  id: string
  username: string
  nickname?: string
}

export interface LoginResponse {
  token: string
  tokenType: string
  expiresInSeconds: number
  user: UserInfo
}

export interface ApiEnvelope<T> {
  code: string
  message: string
  data: T
  requestId?: string
}

export interface ErrorEnvelope {
  code: string
  message: string
  requestId?: string
  retryable?: boolean
  details?: unknown
}

export interface Citation {
  index: number
  docId: string
  docNo?: string
  title: string
  snippet: string
  score: number
  sourceUrl?: string | null
  version?: number
  effectiveAt?: string | null
}

export interface ProductSkuCard {
  skuId: string
  skuName: string
  price: string
  stockStatus?: string
}

export interface ProductCard {
  productId: string
  name: string
  category?: string
  brand?: string
  minPrice?: string
  maxPrice?: string
  imageUrl?: string
  productUrl?: string
  inStock?: boolean
  skus?: ProductSkuCard[]
  // 兼容历史消息中的旧格式（按 SKU 平铺的卡片）
  skuId?: string
  skuName?: string
  price?: string
  stockStatus?: string
}

export interface HandoffContactInfo {
  label?: string
  channel?: string
  hours?: string
}

export interface HandoffInfo {
  reasonCode?: string
  reason?: string
  message?: string
  contact?: HandoffContactInfo
}

export interface ConversationSummary {
  conversationId: string
  title: string
  lastMessageAt?: string | null
  createdAt?: string | null
}

export interface MessageItem {
  messageId: string
  role: string
  content: string
  finishReason?: string | null
  citations?: Citation[] | null
  productCards?: ProductCard[] | null
  handoff?: HandoffInfo | null
  promptTokens?: number
  completionTokens?: number
  latencyMs?: number
  createdAt?: string
}

export interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  status: 'streaming' | 'done' | 'error'
  finishReason?: string
  citations?: Citation[]
  products?: ProductCard[]
  toolLabel?: string
  errorMessage?: string
  requestId?: string
  retryText?: string
  clientMessageId?: string
  conversationId?: string
  createdAt?: string
}
