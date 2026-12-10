import { createI18n } from 'vue-i18n'
import zh from './zh.json'
import en from './en.json'

/**
 * 界面多语言装配。
 *
 * 注意：这里的语言只影响界面文案，与 AI 生成内容使用的语言是两套机制
 * （后者由各 Agent 提示词与目标语言决定），不要混用。
 */

export type Locale = 'zh' | 'en'
export const SUPPORTED_LOCALES: readonly Locale[] = ['zh', 'en'] as const

/** Element Plus 的内置文案（分页、日期选择器等）随界面语言切换。 */
export function isLocale(value: unknown): value is Locale {
  return value === 'zh' || value === 'en'
}

/** 读取上次选择的语言；没有就按浏览器语言猜（中文优先，其余回落英文）。 */
export function initialLocale(): Locale {
  const saved = localStorage.getItem('locale')
  if (isLocale(saved)) return saved
  return navigator.language.toLowerCase().startsWith('zh') ? 'zh' : 'en'
}

/** 语言变化时同步 <html lang>：浏览器翻译、字体回退、无障碍朗读都依赖它。 */
export function applyDocumentLocale(locale: Locale): void {
  document.documentElement.lang = locale === 'zh' ? 'zh-CN' : 'en'
  localStorage.setItem('locale', locale)
}

export const i18n = createI18n({
  legacy: false,
  locale: initialLocale(),
  fallbackLocale: 'en',
  messages: { zh, en },
})
