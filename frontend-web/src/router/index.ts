import { createRouter, createWebHistory } from 'vue-router'

import { TOKEN_KEY } from '../api/http'
import ChatView from '../views/ChatView.vue'
import LoginView from '../views/LoginView.vue'
import OrderDetailView from '../views/OrderDetailView.vue'
import ProductCatalogView from '../views/ProductCatalogView.vue'
import ProductDetailView from '../views/ProductDetailView.vue'
import SourceDetailView from '../views/SourceDetailView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/chat' },
    { path: '/login', name: 'login', component: LoginView, meta: { public: true } },
    { path: '/chat', name: 'chat', component: ChatView },
    { path: '/products', name: 'product-catalog', component: ProductCatalogView },
    { path: '/products/:productId', name: 'product-detail', component: ProductDetailView },
    { path: '/orders/:orderNo', name: 'order-detail', component: OrderDetailView },
    { path: '/sources/:docNo', name: 'source-detail', component: SourceDetailView },
    { path: '/:pathMatch(.*)*', redirect: '/chat' },
  ],
})

router.beforeEach((to) => {
  const token = localStorage.getItem(TOKEN_KEY)
  if (!to.meta.public && !token) {
    return { name: 'login' }
  }
  if (to.name === 'login' && token) {
    return { name: 'chat' }
  }
  return true
})

export default router
