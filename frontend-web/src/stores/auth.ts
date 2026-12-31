import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

import { TOKEN_KEY, USER_KEY, apiRequest } from '../api/http'
import type { LoginResponse, UserInfo } from '../types'

function readStoredUser(): UserInfo | null {
  try {
    const raw = localStorage.getItem(USER_KEY)
    return raw ? (JSON.parse(raw) as UserInfo) : null
  } catch {
    return null
  }
}

export const useAuthStore = defineStore('auth', () => {
  const token = ref<string | null>(localStorage.getItem(TOKEN_KEY))
  const user = ref<UserInfo | null>(readStoredUser())
  const isAuthenticated = computed(() => Boolean(token.value))

  function applySession(data: LoginResponse): void {
    token.value = data.token
    user.value = data.user
    localStorage.setItem(TOKEN_KEY, data.token)
    localStorage.setItem(USER_KEY, JSON.stringify(data.user))
  }

  async function login(username: string, password: string): Promise<void> {
    const data = await apiRequest<LoginResponse>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    })
    applySession(data)
  }

  async function register(username: string, password: string, nickname: string): Promise<void> {
    const data = await apiRequest<LoginResponse>('/api/auth/register', {
      method: 'POST',
      body: JSON.stringify({ username, password, nickname }),
    })
    applySession(data)
  }

  function logout(): void {
    token.value = null
    user.value = null
    localStorage.removeItem(TOKEN_KEY)
    localStorage.removeItem(USER_KEY)
  }

  return { token, user, isAuthenticated, login, register, logout }
})
