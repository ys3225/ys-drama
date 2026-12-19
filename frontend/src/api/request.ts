import axios, { type AxiosError } from 'axios'
import { ElMessage } from 'element-plus'
import { i18n } from '@/locales'

/** 非组件上下文取词条：拦截器与路由守卫拿不到 useI18n() */
const t = (key: string, named?: Record<string, unknown>): string =>
  named ? i18n.global.t(key, named) : i18n.global.t(key)

declare module 'axios' {
  export interface AxiosRequestConfig {
    /** 失败时不弹全局错误提示，由调用方自行处理（如探测尚未启动的工作流） */
    silent?: boolean
  }
}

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

request.interceptors.response.use(
  (response) => {
    const body = response.data as ApiResponse<unknown>
    if (body && typeof body === 'object' && 'code' in body) {
      if (body.code !== 0) {
        if (!response.config.silent) ElMessage.error(body.message || t('common.failed'))
        return Promise.reject(new Error(body.message))
      }
      return body.data
    }
    return response.data
  },
  (error: AxiosError) => {
    const status = error.response?.status
    if (status === 401) {
      window.dispatchEvent(new Event('studio-expired'))
    } else if (!error.config?.silent) {
      const detail = (error.response?.data as { detail?: unknown })?.detail
      ElMessage.error(
        typeof detail === 'string' ? detail : t('errors.requestFailed', { status: status ?? t('errors.networkError') }),
      )
    }
    return Promise.reject(error)
  },
)

export default request
