import { useI18n as useVueI18n } from 'vue-i18n'
import { applyDocumentLocale, isLocale, type Locale } from '@/locales'

/**
 * 语言切换封装。
 * 注意：界面 i18n 与 AI 生成语言是两套机制，不要混为一谈。
 */
export function useI18n() {
  const { locale, t } = useVueI18n()

  const setLocale = (lang: Locale): void => {
    if (!isLocale(lang)) return
    locale.value = lang
    applyDocumentLocale(lang)
  }

  return { locale, t, setLocale }
}
