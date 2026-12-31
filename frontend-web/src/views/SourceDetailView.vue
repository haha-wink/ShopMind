<template>
  <div class="detail-page">
    <header class="detail-header">
      <button type="button" class="back-btn" @click="goBack">← 返回聊天</button>
      <h1>引用来源</h1>
    </header>
    <div v-if="loading" class="detail-state">加载中…</div>
    <div v-else-if="errorMessage" class="detail-state error">{{ errorMessage }}</div>
    <div v-else-if="source" class="detail-card">
      <h2>{{ source.title }}</h2>
      <p class="sub">
        <span v-if="source.category">{{ source.category }} ｜ </span>
        编号：{{ source.docNo }} ｜ 版本：v{{ source.version }}
      </p>
      <p class="sub">
        <span v-if="source.effectiveFrom">生效时间：{{ formatTime(source.effectiveFrom) }} ｜ </span>
        <span v-if="source.effectiveUntil">截止时间：{{ formatTime(source.effectiveUntil) }} ｜ </span>
        <span v-if="source.updatedAt">更新时间：{{ formatTime(source.updatedAt) }}</span>
      </p>
      <p v-if="source.sourceUrl" class="sub">原始来源：{{ source.sourceUrl }}</p>
      <pre class="content">{{ source.content }}</pre>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { ApiError } from '../api/http'
import { fetchKbSource, type KbSourceDetail } from '../api/catalog'

const route = useRoute()
const router = useRouter()
const source = ref<KbSourceDetail | null>(null)
const loading = ref(true)
const errorMessage = ref('')

function formatTime(value?: string | null): string {
  if (!value) {
    return ''
  }
  return value.replace('T', ' ').slice(0, 16)
}

function goBack(): void {
  if (window.history.length > 1) {
    router.back()
  } else {
    router.push('/chat')
  }
}

onMounted(async () => {
  try {
    source.value = await fetchKbSource(String(route.params.docNo ?? ''))
  } catch (error) {
    errorMessage.value = error instanceof ApiError ? error.message : '来源文档加载失败，请稍后重试'
  } finally {
    loading.value = false
  }
})
</script>

<style scoped>
.detail-page {
  min-height: 100vh;
  padding: 24px;
  background: #f5f7fb;
  color: #1f2937;
}
.detail-header {
  display: flex;
  align-items: center;
  gap: 16px;
  margin-bottom: 16px;
}
.detail-header h1 {
  margin: 0;
  font-size: 20px;
}
.back-btn {
  border: 1px solid #d1d5db;
  background: #fff;
  border-radius: 999px;
  padding: 6px 14px;
  cursor: pointer;
  color: #374151;
}
.detail-state {
  padding: 32px;
  text-align: center;
  color: #6b7280;
}
.detail-state.error {
  color: #b91c1c;
}
.detail-card {
  max-width: 760px;
  margin: 0 auto;
  padding: 24px;
  border-radius: 16px;
  background: #fff;
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.06);
}
.detail-card h2 {
  margin: 0 0 10px;
  font-size: 22px;
}
.sub {
  margin: 0 0 6px;
  color: #6b7280;
  font-size: 13px;
  word-break: break-all;
}
.content {
  margin: 16px 0 0;
  padding: 16px;
  border-radius: 10px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: inherit;
  font-size: 14px;
  line-height: 1.75;
  color: #334155;
}
</style>
