import { useI18n } from '@/composables/useI18n'

const STAGE_LABEL_KEYS: Record<string, string> = {
  script: 'studio.workflow.stages.script',
  assets: 'studio.workflow.stages.assets',
  storyboard: 'studio.workflow.stages.storyboard',
}

/**
 * 闸门名称按当前界面语言翻译；未知阶段回退后端 interrupt 下发的 label。
 * 返回值在模板/computed 中调用会随 locale 变化重新渲染。
 */
export function useGateLabel() {
  const { t } = useI18n()
  return (gate: { stage?: string; label?: string } | null | undefined): string => {
    if (!gate) return ''
    const key = gate.stage ? STAGE_LABEL_KEYS[gate.stage] : undefined
    return key ? t(key) : gate.label || gate.stage || ''
  }
}
