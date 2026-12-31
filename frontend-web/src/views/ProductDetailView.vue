<template>
  <div class="detail-page">
    <header class="detail-header">
      <button type="button" class="back-btn" @click="goBack">← 返回聊天</button>
      <h1>商品详情</h1>
    </header>
    <div v-if="loading" class="detail-state">加载中…</div>
    <div v-else-if="errorMessage" class="detail-state error">{{ errorMessage }}</div>
    <div v-else-if="product" class="detail-card">
      <div class="product-head">
        <img
          v-if="product.mainImageUrl && !imageBroken"
          :src="product.mainImageUrl"
          :alt="product.name"
          class="product-image"
          @error="imageBroken = true"
        />
        <div class="product-meta">
          <h2>{{ product.name }}</h2>
          <p class="sub">品牌：{{ product.brand || '-' }} ｜ 分类：{{ product.category || '-' }} ｜ 编号：{{ product.productNo }}</p>
          <p class="price">¥{{ product.minPrice }}<span v-if="product.maxPrice !== product.minPrice"> ~ ¥{{ product.maxPrice }}</span></p>
          <p class="stock" :class="product.inStock ? 'in' : 'out'">{{ product.inStock ? '有货' : '暂时缺货' }}</p>
          <p v-if="product.description" class="desc">{{ product.description }}</p>
        </div>
      </div>
      <h3>规格与库存</h3>
      <div class="sku-list">
        <div v-for="sku in product.skus" :key="sku.skuId" class="sku-item">
          <div>
            <strong>{{ sku.name }}</strong>
            <span v-if="sku.skuNo" class="sku-no">（{{ sku.skuNo }}）</span>
          </div>
          <div class="sku-right">
            <span class="sku-price">¥{{ sku.price }}</span>
            <span class="stock-tag" :class="stockClass(sku.stockStatus)">{{ stockLabel(sku.stockStatus) }}（{{ sku.availableStock }}）</span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { ApiError } from '../api/http'
import { fetchProductDetail, type ProductDetail } from '../api/catalog'

const route = useRoute()
const router = useRouter()
const product = ref<ProductDetail | null>(null)
const loading = ref(true)
const errorMessage = ref('')
const imageBroken = ref(false)

function stockLabel(status: string): string {
  if (status === 'OUT_OF_STOCK') return '缺货'
  if (status === 'LOW_STOCK') return '库存紧张'
  return '有货'
}

function stockClass(status: string): string {
  if (status === 'OUT_OF_STOCK') return 'out'
  if (status === 'LOW_STOCK') return 'low'
  return 'in'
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
    product.value = await fetchProductDetail(String(route.params.productId ?? ''))
  } catch (error) {
    errorMessage.value = error instanceof ApiError ? error.message : '商品加载失败，请稍后重试'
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
.product-head {
  display: flex;
  gap: 20px;
  align-items: flex-start;
}
.product-image {
  width: 140px;
  height: 140px;
  object-fit: cover;
  border-radius: 12px;
  background: #f3f4f6;
}
.product-meta h2 {
  margin: 0 0 8px;
}
.sub {
  color: #6b7280;
  font-size: 13px;
  margin: 0 0 8px;
}
.price {
  font-size: 22px;
  font-weight: 700;
  color: #dc2626;
  margin: 6px 0;
}
.stock {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 12px;
}
.stock.in,
.stock-tag.in {
  background: #dcfce7;
  color: #166534;
}
.stock.low,
.stock-tag.low {
  background: #fef3c7;
  color: #92400e;
}
.stock.out,
.stock-tag.out {
  background: #fee2e2;
  color: #991b1b;
}
.desc {
  color: #4b5563;
  line-height: 1.6;
}
.sku-list {
  display: grid;
  gap: 10px;
}
.sku-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 12px 14px;
  border: 1px solid #e5e7eb;
  border-radius: 10px;
}
.sku-no {
  color: #9ca3af;
  font-size: 12px;
}
.sku-right {
  display: flex;
  align-items: center;
  gap: 12px;
}
.sku-price {
  font-weight: 600;
}
.stock-tag {
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 999px;
}
</style>
