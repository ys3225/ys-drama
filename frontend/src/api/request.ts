import axios, { type AxiosError } from 'axios'
import { ElMessage } from 'element-plus'
import { i18n } from '@/locales'

/** 非组件上下文取词条：拦截器与路由守卫拿不到 useI18n() */
const t = (key: string, named?: Record<string, unknown>): string =>
  named ? i18n.global.t(key, named) : i18n.global.t(key)

// 后端统一响应结构 { code, message, data }
export interface ApiResponse<T> {
  code: number
  message: string
  data: T
}

const request = axios.create({
  baseURL: '/api/v1',
  timeout: 30000,
})

request.interceptors.request.use((config) => {
  const token = localStorage.getItem('token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

request.interceptors.response.use(
  (response) => {
    const body = response.data as ApiResponse<unknown>
    if (body && typeof body === 'object' && 'code' in body) {
      if (body.code !== 0) {
        ElMessage.error(body.message || t('common.failed'))
        return Promise.reject(new Error(body.message))
      }
      return body.data
    }
    return response.data
  },
  (error: AxiosError) => {
    const status = error.response?.status
    if (status === 401) {
      ElMessage.error(t('errors.sessionExpired'))
    } else {
      ElMessage.error(
        t('errors.requestFailed', { status: status ?? t('errors.networkError') }),
      )
    }
    return Promise.reject(error)
  },
)

export default request
