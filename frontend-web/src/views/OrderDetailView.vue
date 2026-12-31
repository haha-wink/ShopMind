<template>
  <div class="detail-page">
    <header class="detail-header">
      <button type="button" class="back-btn" @click="goBack">← 返回聊天</button>
      <h1>订单详情</h1>
    </header>
    <div v-if="loading" class="detail-state">加载中…</div>
    <div v-else-if="errorMessage" class="detail-state error">{{ errorMessage }}</div>
    <div v-else-if="data" class="detail-card">
      <div class="order-head">
        <div>
          <h2>订单号：{{ order.orderNo }}</h2>
          <p class="sub">下单时间：{{ formatTime(order.createdAt) }}</p>
        </div>
        <span class="status-tag">{{ statusLabel(order.status) }}</span>
      </div>
      <div class="summary-row">
        <span>实付金额：<strong>¥{{ order.payAmount }}</strong></span>
        <span v-if="order.carrier">承运商：{{ order.carrier }}</span>
        <span v-if="order.trackingNo">快递单号：{{ order.trackingNo }}</span>
      </div>

      <h3>商品明细</h3>
      <div class="item-list">
        <div v-for="(item, index) in order.items" :key="index" class="item-row">
          <span>{{ item.productName }}（{{ item.skuName }}）× {{ item.quantity }}</span>
          <span>¥{{ item.unitPrice }}</span>
        </div>
      </div>

      <h3>物流轨迹</h3>
      <div v-if="traces.length === 0" class="empty-tip">暂无物流轨迹</div>
      <div v-else class="trace-list">
        <div v-for="(trace, index) in traces" :key="index" class="trace-item">
          <div class="trace-dot" :class="{ latest: index === 0 }" />
          <div>
            <div class="trace-desc">{{ trace.description }}<span v-if="trace.location">（{{ trace.location }}）</span></div>
            <div class="trace-time">{{ formatTime(trace.traceTime) }}</div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { ApiError } from '../api/http'
import { fetchOrderDetail, type OrderPageData } from '../api/catalog'

const route = useRoute()
const router = useRouter()
const data = ref<OrderPageData | null>(null)
const loading = ref(true)
const errorMessage = ref('')

const order = computed(() => data.value!.order)
const traces = computed(() => data.value?.logistics?.traces ?? [])

const STATUS_LABELS: Record<string, string> = {
  PENDING_PAYMENT: '待支付',
  PAID: '已支付待发货',
  SHIPPED: '已发货运输中',
  DELIVERED: '已签收',
  CANCELLED: '已取消',
  CLOSED: '已关闭',
}

function statusLabel(status: string): string {
  return STATUS_LABELS[status] ?? status
}

function formatTime(value?: string | null): string {
  if (!value) return '-'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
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
    data.value = await fetchOrderDetail(String(route.params.orderNo ?? ''))
  } catch (error) {
    errorMessage.value = error instanceof ApiError ? error.message : '订单加载失败，请稍后重试'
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
.order-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}
.order-head h2 {
  margin: 0 0 6px;
  font-size: 18px;
}
.sub {
  color: #6b7280;
  font-size: 13px;
  margin: 0;
}
.status-tag {
  background: #eef2ff;
  color: #3730a3;
  padding: 4px 12px;
  border-radius: 999px;
  font-size: 13px;
  white-space: nowrap;
}
.summary-row {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  margin: 16px 0 8px;
  font-size: 14px;
  color: #4b5563;
}
.item-list {
  display: grid;
  gap: 8px;
  margin-bottom: 20px;
}
.item-row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  font-size: 14px;
}
.empty-tip {
  color: #9ca3af;
  font-size: 14px;
}
.trace-list {
  display: grid;
  gap: 14px;
}
.trace-item {
  display: flex;
  gap: 12px;
  align-items: flex-start;
}
.trace-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: #cbd5e1;
  margin-top: 5px;
  flex-shrink: 0;
}
.trace-dot.latest {
  background: #2563eb;
  box-shadow: 0 0 0 4px rgba(37, 99, 235, 0.15);
}
.trace-desc {
  font-size: 14px;
}
.trace-time {
  color: #9ca3af;
  font-size: 12px;
  margin-top: 2px;
}
</style>
