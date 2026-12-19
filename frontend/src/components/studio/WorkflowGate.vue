<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  ElButton, ElDialog, ElIcon, ElInput, ElMessage, ElTable, ElTableColumn, ElTag,
} from 'element-plus'
import { Loading, WarningFilled } from '@element-plus/icons-vue'
import type { WorkflowDecision, WorkflowGate } from '@/api/workflows'
import { useI18n } from '@/composables/useI18n'
import { useGateLabel } from '@/composables/useGateLabel'

const props = defineProps<{
  modelValue: boolean
  gate: WorkflowGate | null
  busy: boolean
  decision: WorkflowDecision | null
}>()

const emit = defineEmits<{
  'update:modelValue': [value: boolean]
  decide: [action: WorkflowDecision, feedback: string]
}>()

const { t } = useI18n()
const gateLabel = useGateLabel()
const feedback = ref('')

// 每次闸门结果刷新（通过后的下一阶段 / 驳回重做后的新快照）都清空上一轮意见，
// 避免把旧意见误带到下一次提交。
watch(
  () => props.gate,
  () => {
    feedback.value = ''
  },
)

const scriptPreview = computed(() =>
  props.gate ? props.gate.preview || props.gate.result_preview || '' : '',
)

const nameGroups = computed(() => {
  const names = props.gate?.names
  return [
    { key: 'characters', label: t('studio.workflow.characters'), names: names?.characters ?? [] },
    { key: 'scenes', label: t('studio.workflow.scenes'), names: names?.scenes ?? [] },
    { key: 'props', label: t('studio.workflow.props'), names: names?.props ?? [] },
  ]
})

function onVisible(value: boolean): void {
  if (props.busy && !value) return
  emit('update:modelValue', value)
}

function close(): void {
  if (props.busy) return
  emit('update:modelValue', false)
}

function submit(action: WorkflowDecision): void {
  if (props.busy) return
  const note = feedback.value.trim()
  if (action === 'reject' && !note) {
    ElMessage.warning(t('studio.workflow.feedbackRequired'))
    return
  }
  emit('decide', action, note)
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    :title="gate ? t('studio.workflow.gateTitle', { label: gateLabel(gate) }) : ''"
    width="min(760px, 94vw)"
    :close-on-click-modal="!busy"
    :close-on-press-escape="!busy"
    :show-close="!busy"
    @update:model-value="onVisible"
  >
    <template v-if="gate">
      <div class="gate-head">
        <el-tag type="warning" effect="dark">{{ gateLabel(gate) }}</el-tag>
        <span class="gate-summary">{{ gate.summary }}</span>
      </div>

      <template v-if="gate.stage === 'script'">
        <div class="gate-section-title">{{ t('studio.workflow.scriptPreview') }}</div>
        <el-input
          v-if="scriptPreview"
          type="textarea"
          :rows="12"
          readonly
          :model-value="scriptPreview"
        />
        <div v-else class="gate-empty">{{ t('studio.workflow.none') }}</div>
      </template>

      <template v-else-if="gate.stage === 'assets'">
        <div v-for="group in nameGroups" :key="group.key" class="gate-group">
          <div class="gate-section-title">{{ group.label }}</div>
          <div class="gate-tags">
            <el-tag v-for="name in group.names" :key="name" type="info">{{ name }}</el-tag>
            <span v-if="!group.names.length" class="gate-empty">{{ t('studio.workflow.none') }}</span>
          </div>
        </div>
      </template>

      <template v-else-if="gate.stage === 'storyboard'">
        <el-table v-if="gate.shots?.length" :data="gate.shots" max-height="300" size="small" border>
          <el-table-column :label="t('studio.workflow.shotNo')" prop="shot_number" width="72" />
          <el-table-column :label="t('studio.workflow.scriptScene')" width="72">
            <template #default="{ row }">{{ row.script_scene ?? '—' }}</template>
          </el-table-column>
          <el-table-column :label="t('studio.workflow.shotTitle')" prop="title" show-overflow-tooltip />
          <el-table-column :label="t('studio.workflow.duration')" prop="duration" width="96" />
        </el-table>
        <div v-else class="gate-empty">{{ t('studio.workflow.noShots') }}</div>

        <div v-if="gate.warnings?.length" class="gate-warnings">
          <div class="gate-warnings__title">
            <el-icon><WarningFilled /></el-icon>
            {{ t('studio.workflow.warnings', { n: gate.warnings.length }) }}
          </div>
          <ul>
            <li v-for="(warning, index) in gate.warnings" :key="index">{{ warning }}</li>
          </ul>
        </div>
      </template>

      <div class="gate-feedback">
        <div class="gate-section-title">{{ t('studio.workflow.feedbackLabel') }}</div>
        <el-input
          v-model="feedback"
          type="textarea"
          :rows="3"
          :disabled="busy"
          :placeholder="t('studio.workflow.feedbackPlaceholder')"
        />
      </div>

      <div v-if="busy" class="gate-running" role="status">
        <el-icon class="is-loading"><Loading /></el-icon>
        {{ decision === 'reject' ? t('studio.workflow.runningReject') : t('studio.workflow.runningApprove') }}
      </div>
      <p v-else class="gate-note">{{ t('studio.workflow.gateNote') }}</p>
    </template>

    <template #footer>
      <el-button :disabled="busy" @click="close">{{ t('studio.workflow.close') }}</el-button>
      <el-button
        type="danger"
        plain
        :disabled="busy"
        :loading="busy && decision === 'reject'"
        @click="submit('reject')"
      >
        {{ t('studio.workflow.reject') }}
      </el-button>
      <el-button
        type="primary"
        :disabled="busy"
        :loading="busy && decision === 'approve'"
        @click="submit('approve')"
      >
        {{ t('studio.workflow.approve') }}
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.gate-head { display: flex; align-items: center; gap: 10px; margin-bottom: 14px; flex-wrap: wrap; }
.gate-summary { font-size: 14px; font-weight: 600; color: var(--color-text); }
.gate-section-title { font-size: 12px; color: var(--color-muted); letter-spacing: .3px; margin: 12px 0 6px; }
.gate-group { margin-bottom: 2px; }
.gate-tags { display: flex; flex-wrap: wrap; gap: 6px; }
.gate-empty { color: var(--color-muted); font-size: 13px; }
.gate-warnings {
  margin-top: 12px; padding: 10px 12px; border-radius: 8px;
  border: 1px solid rgba(230, 162, 60, .35); background: rgba(230, 162, 60, .08);
}
.gate-warnings__title {
  display: flex; align-items: center; gap: 6px; margin-bottom: 6px;
  font-size: 13px; font-weight: 600; color: var(--el-color-warning);
}
.gate-warnings ul {
  margin: 0; padding-left: 18px; max-height: 140px; overflow: auto;
  font-size: 13px; color: var(--color-text);
}
.gate-feedback { margin-top: 6px; }
.gate-running {
  display: flex; align-items: center; gap: 8px; margin-top: 12px;
  font-size: 13px; color: var(--color-primary);
}
.gate-note { margin: 12px 0 0; font-size: 12px; color: var(--color-muted); }
:deep(.el-textarea__inner) { font-size: 13px; line-height: 1.7; }
:deep(.el-table) { font-size: 13px; }
</style>
