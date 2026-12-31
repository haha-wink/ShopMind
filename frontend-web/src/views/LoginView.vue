<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import { ApiError } from '../api/http'
import { useAuthStore } from '../stores/auth'

const router = useRouter()
const authStore = useAuthStore()

const mode = ref<'login' | 'register'>('login')
const form = reactive({
  username: 'demo',
  password: '',
  nickname: '',
})
const loading = ref(false)
const errorMessage = ref('')

function switchMode(next: 'login' | 'register'): void {
  mode.value = next
  errorMessage.value = ''
  if (next === 'register' && form.username === 'demo') {
    form.username = ''
  }
}

async function handleSubmit(): Promise<void> {
  if (loading.value) {
    return
  }
  errorMessage.value = ''
  const username = form.username.trim()
  if (!username || !form.password) {
    errorMessage.value = '请输入用户名和密码'
    return
  }
  if (mode.value === 'register') {
    if (!/^[A-Za-z0-9_]{4,20}$/.test(username)) {
      errorMessage.value = '用户名需为 4-20 位字母、数字或下划线'
      return
    }
    if (!/^(?=.*[A-Za-z])(?=.*\d).{8,32}$/.test(form.password)) {
      errorMessage.value = '密码需为 8-32 位且同时包含字母和数字'
      return
    }
    if (!form.nickname.trim()) {
      errorMessage.value = '请输入昵称'
      return
    }
    if (form.nickname.trim().length > 20) {
      errorMessage.value = '昵称不能超过 20 个字符'
      return
    }
  }
  loading.value = true
  try {
    if (mode.value === 'login') {
      await authStore.login(username, form.password)
    } else {
      await authStore.register(username, form.password, form.nickname.trim())
    }
    await router.push({ name: 'chat' })
  } catch (error) {
    errorMessage.value =
      error instanceof ApiError
        ? error.message
        : mode.value === 'login'
          ? '登录失败，请稍后重试'
          : '注册失败，请稍后重试'
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="login-page">
    <div class="login-card">
      <h1>ShopMind 智能客服</h1>
      <p class="subtitle">商品咨询 · 订单物流 · 售后服务</p>

      <div class="auth-tabs">
        <button type="button" class="auth-tab" :class="{ active: mode === 'login' }" @click="switchMode('login')">
          登录
        </button>
        <button type="button" class="auth-tab" :class="{ active: mode === 'register' }" @click="switchMode('register')">
          注册
        </button>
      </div>

      <el-form label-position="top" @submit.prevent="handleSubmit">
        <el-form-item label="用户名">
          <el-input
            v-model="form.username"
            placeholder="4-20 位字母、数字或下划线"
            size="large"
            autocomplete="username"
          />
        </el-form-item>
        <el-form-item v-if="mode === 'register'" label="昵称">
          <el-input
            v-model="form.nickname"
            placeholder="聊天中如何称呼你（1-20 字）"
            size="large"
            maxlength="20"
            autocomplete="nickname"
          />
        </el-form-item>
        <el-form-item label="密码">
          <el-input
            v-model="form.password"
            type="password"
            :placeholder="mode === 'register' ? '8-32 位，需同时包含字母和数字' : '请输入密码'"
            size="large"
            show-password
            :autocomplete="mode === 'register' ? 'new-password' : 'current-password'"
            @keyup.enter="handleSubmit"
          />
        </el-form-item>

        <el-alert v-if="errorMessage" :title="errorMessage" type="error" :closable="false" show-icon class="mb-12" />

        <el-button type="primary" size="large" class="submit-btn" :loading="loading" @click="handleSubmit">
          {{ mode === 'login' ? '登录' : '注册并登录' }}
        </el-button>
      </el-form>

      <p v-if="mode === 'login'" class="hint">演示账号：demo / ShopMind@123</p>
      <p v-else class="hint">注册后自动登录，会话与消息仅本人可见</p>
    </div>
  </div>
</template>
