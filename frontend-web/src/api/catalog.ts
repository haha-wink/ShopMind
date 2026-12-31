import { apiRequest } from './http'

export interface ProductSkuDetail {
  skuId: string
  skuNo?: string
  name: string
  price: string
  availableStock: number
  stockStatus: string
}

export interface ProductDetail {
  productId: string
  productNo: string
  name: string
  category?: string
  brand?: string
  description?: string
  minPrice: string
  maxPrice: string
  mainImageUrl?: string
  inStock: boolean
  skus: ProductSkuDetail[]
}

export interface OrderLineItem {
  productName: string
  skuName: string
  quantity: number
  unitPrice: string
}

export interface OrderDetail {
  orderId: string
  orderNo: string
  status: string
  totalAmount: string
  payAmount: string
  carrier?: string
  trackingNo?: string
  createdAt?: string
  paidAt?: string
  shippedAt?: string
  items: OrderLineItem[]
}

export interface LogisticsTrace {
  traceTime: string
  status?: string
  description: string
  location?: string
}

export interface OrderPageData {
  order: OrderDetail
  logisticsSummary?: {
    carrier?: string
    trackingNo?: string
    latestStatus?: string
    latestTrace?: LogisticsTrace
  } | null
  logistics: {
    orderNo: string
    orderStatus?: string
    carrier?: string
    trackingNo?: string
    traces: LogisticsTrace[]
  }
}

export interface CatalogModule {
  category: string
  products: ProductDetail[]
}

export interface ProductCatalog {
  total: number
  modules: CatalogModule[]
}

export function fetchProductCatalog(): Promise<ProductCatalog> {
  return apiRequest<ProductCatalog>('/api/products')
}

export function fetchProductDetail(productId: string): Promise<ProductDetail> {
  return apiRequest<ProductDetail>(`/api/products/${encodeURIComponent(productId)}`)
}

export function fetchOrderDetail(orderNo: string): Promise<OrderPageData> {
  return apiRequest<OrderPageData>(`/api/orders/${encodeURIComponent(orderNo)}`)
}

export interface KbSourceDetail {
  docNo: string
  title: string
  sourceType?: string
  category?: string
  content: string
  sourceUrl?: string
  version: number
  effectiveFrom?: string | null
  effectiveUntil?: string | null
  updatedAt?: string | null
}

export function fetchKbSource(docNo: string): Promise<KbSourceDetail> {
  return apiRequest<KbSourceDetail>(`/api/sources/${encodeURIComponent(docNo)}`)
}
