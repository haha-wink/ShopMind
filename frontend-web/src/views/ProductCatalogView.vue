<template>
  <div class="catalog-page">
    <header class="catalog-header">
      <button type="button" class="back-btn" @click="goBack">← 返回聊天</button>
      <h1>全部商品</h1>
      <span v-if="catalog" class="catalog-total">共 {{ catalog.total }} 件 · {{ catalog.modules.length }} 个分类</span>
    </header>

    <div v-if="loading" class="catalog-state">加载中…</div>
    <div v-else-if="errorMessage" class="catalog-state error">
      <span>{{ errorMessage }}</span>
      <button type="button" class="retry-btn" @click="loadCatalog">重试</button>
    </div>
    <div v-else-if="catalog && catalog.modules.length === 0" class="catalog-state">商城里暂时没有在售商品</div>
    <template v-else-if="catalog">
      <section v-for="module in catalog.modules" :key="module.category" class="catalog-module">
        <div class="module-head">
          <h2>{{ module.category }}</h2>
          <span>{{ module.products.length }} 件</span>
        </div>
        <div class="product-grid">
          <article v-for="product in module.products" :key="product.productId" class="catalog-card">
            <div class="card-head">
              <h3>{{ product.name }}</h3>
              <span class="stock-pill" :class="product.inStock ? 'in' : 'out'">
                {{ product.inStock ? '有货' : '暂时缺货' }}
              </span>
            </div>
            <p class="card-sub">{{ product.brand || 'ShopMind' }} · 编号 {{ product.productNo }}</p>
            <p v-if="product.description" class="card-desc">{{ product.description }}</p>
            <p class="card-price">
              ¥{{ product.minPrice }}<span v-if="product.maxPrice !== product.minPrice"> ~ ¥{{ product.maxPrice }}</span>
            </p>
            <div class="sku-chips">
              <span
                v-for="sku in product.skus"
                :key="sku.skuId"
                class="sku-chip"
                :class="stockClass(sku.stockStatus)"
              >
                {{ sku.name }} ¥{{ sku.price }} · {{ stockLabel(sku.stockStatus) }}
              </span>
            </div>
            <router-link class="detail-link" :to="`/products/${product.productId}`">查看详情 →</router-link>
          </article>
        </div>
      </section>
    </template>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { ApiError } from '../api/http'
import { fetchProductCatalog, type ProductCatalog } from '../api/catalog'

const router = useRouter()
const catalog = ref<ProductCatalog | null>(null)
const loading = ref(true)
const errorMessage = ref('')

function stockLabel(status?: string): string {
  if (status === 'OUT_OF_STOCK') return '缺货'
  if (status === 'LOW_STOCK') return '库存紧张'
  return status === 'IN_STOCK' ? '有货' : ''
}

function stockClass(status?: string): string {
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

async function loadCatalog(): Promise<void> {
  loading.value = true
  errorMessage.value = ''
  try {
    catalog.value = await fetchProductCatalog()
  } catch (error) {
    errorMessage.value = error instanceof ApiError ? error.message : '商品总览加载失败，请稍后重试'
  } finally {
    loading.value = false
  }
}

onMounted(loadCatalog)
</script>

<style scoped>
.catalog-page {
  min-height: 100vh;
  padding: 24px;
  background: #f5f7fb;
  color: #1f2937;
}
.catalog-header {
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
  margin-bottom: 20px;
}
.catalog-header h1 {
  margin: 0;
  font-size: 20px;
}
.catalog-total {
  font-size: 13px;
  color: #6b7280;
}
.back-btn,
.retry-btn {
  border: 1px solid #d1d5db;
  background: #fff;
  border-radius: 999px;
  padding: 6px 14px;
  cursor: pointer;
  color: #374151;
}
.retry-btn {
  margin-left: 10px;
  color: #2563eb;
  border-color: #bfdbfe;
}
.catalog-state {
  padding: 40px;
  text-align: center;
  color: #6b7280;
}
.catalog-state.error {
  color: #b91c1c;
}
.catalog-module {
  max-width: 1120px;
  margin: 0 auto 24px;
  padding: 18px 20px 20px;
  border-radius: 16px;
  background: #fff;
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.05);
}
.module-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 14px;
}
.module-head h2 {
  margin: 0;
  font-size: 17px;
}
.module-head span {
  font-size: 12px;
  color: #6b7280;
}
.product-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 14px;
}
.catalog-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 14px;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  background: #fafafa;
}
.card-head {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  align-items: flex-start;
}
.card-head h3 {
  margin: 0;
  font-size: 15px;
  line-height: 1.4;
}
.stock-pill {
  flex: 0 0 auto;
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 999px;
}
.stock-pill.in,
.sku-chip.in {
  background: #dcfce7;
  color: #166534;
}
.stock-pill.out,
.sku-chip.out {
  background: #fee2e2;
  color: #991b1b;
}
.sku-chip.low {
  background: #fef3c7;
  color: #92400e;
}
.card-sub {
  margin: 0;
  font-size: 12px;
  color: #9ca3af;
}
.card-desc {
  margin: 0;
  font-size: 12px;
  line-height: 1.55;
  color: #4b5563;
}
.card-price {
  margin: 2px 0;
  font-size: 16px;
  font-weight: 700;
  color: #dc2626;
}
.sku-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 2px;
}
.sku-chip {
  font-size: 11px;
  line-height: 1.4;
  padding: 2px 7px;
  border-radius: 6px;
  background: #f3f4f6;
  color: #4b5563;
}
.detail-link {
  margin-top: auto;
  padding-top: 8px;
  font-size: 13px;
  color: #2563eb;
  text-decoration: none;
  align-self: flex-start;
}
.detail-link:hover {
  color: #1d4ed8;
}
</style>
