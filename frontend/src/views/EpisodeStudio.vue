<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useTaskStore } from '@/stores/task'
import { useAgentStore } from '@/stores/agent'
import { useRoute, useRouter } from 'vue-router'
import BrandMark from '@/components/BrandMark.vue'
import axios from 'axios'
import {
  ArrowLeft, Setting, Document, Files, Film, List, VideoCamera,
  Connection, MagicStick, CircleCheck, RefreshRight,
} from '@element-plus/icons-vue'
import { ElButton, ElIcon, ElMessage, ElMessageBox } from 'element-plus'
import { useI18n } from '@/composables/useI18n'
import { useGateLabel } from '@/composables/useGateLabel'
import { useDramaStore } from '@/stores/drama'
import {
  getWorkflow, resumeWorkflow, retryWorkflow as retryWorkflowApi, startWorkflow as startWorkflowApi,
  type WorkflowDecision, type WorkflowOutcome,
} from '@/api/workflows'
import ScriptPanel from '@/components/studio/ScriptPanel.vue'
import AssetsPanel from '@/components/studio/AssetsPanel.vue'
import StoryboardPanel from '@/components/studio/StoryboardPanel.vue'
import VideosPanel from '@/components/studio/VideosPanel.vue'
import ExportPanel from '@/components/studio/ExportPanel.vue'
import WorkflowGate from '@/components/studio/WorkflowGate.vue'

const { t } = useI18n()
const gateLabel = useGateLabel()
const route = useRoute()
const router = useRouter()
const store = useDramaStore()
const agent = useAgentStore()
const tasks = useTaskStore()
let detached = false
onUnmounted(() => {
  detached = true
  agent.cancel()
  tasks.stopPolling()
})
const dramaId = Number(route.params.dramaId)
const episodeId = Number(route.params.episodeId)

const icons = [Document, Files, Film, List, VideoCamera]
const labels = ['script','assets','board','tasks','export']
const stages = [
  { id: 'script', labelKey: 'studio.script', descKey: 'studio.scriptDesc' },
  { id: 'assets', labelKey: 'studio.assets', descKey: 'studio.assetsDesc' },
  { id: 'storyboard', labelKey: 'studio.storyboard', descKey: 'studio.storyboardDesc' },
  { id: 'videos', labelKey: 'studio.videos', descKey: 'studio.videosDesc' },
  { id: 'export', labelKey: 'studio.export', descKey: 'studio.exportDesc' },
] as const

type StageId = (typeof stages)[number]['id']
const scriptPanel = ref<InstanceType<typeof ScriptPanel> | null>(null)
const activeStage = ref<StageId>('script')
const exportPanel = ref<InstanceType<typeof ExportPanel> | null>(null)
const requestedShot = ref<number>()
const phase = ref<'loading' | 'ready' | 'failed'>('loading')

// ---- 人工闸门工作流（剧本定稿 → 资产确认 → 分镜定稿） ----
const workflow = ref<WorkflowOutcome | null>(null)
const gateOpen = ref(false)
const workflowBusy = ref(false)
const workflowDecision = ref<WorkflowDecision | null>(null)
const startingWorkflow = ref(false)
const retryingWorkflow = ref(false)
/** 审批/启动后递增，强制当前面板重新挂载以展示工作流写入的新内容 */
const panelKey = ref(0)
const awaitingGate = computed(() =>
  workflow.value?.status === 'awaiting_approval' ? workflow.value.interrupt : null,
)
const workflowStatus = computed(() => workflow.value?.status ?? 'idle')
const GATE_STAGE: Record<string, StageId> = { script: 'script', assets: 'assets', storyboard: 'storyboard' }

async function confirm(message: string): Promise<boolean> {
  try {
    await ElMessageBox.confirm(message, t('common.tip'), { type: 'warning' })
    return true
  } catch {
    return false
  }
}

async function loadWorkflow(): Promise<void> {
  try {
    const outcome = await getWorkflow(episodeId)
    if (detached) return
    workflow.value = outcome
    // 刷新页面时若仍停在闸门，直接恢复审批卡片，避免流程被遗忘
    if (outcome.status === 'awaiting_approval' && outcome.interrupt) gateOpen.value = true
  } catch (error) {
    if (detached) return
    // 404 = 该分集尚未启动过工作流，属于正常初始状态
    if (axios.isAxiosError(error) && error.response?.status === 404) workflow.value = null
  }
}

async function applyOutcome(outcome: WorkflowOutcome): Promise<void> {
  workflow.value = outcome
  try {
    await store.getEpisode(episodeId)
  } catch {
    // 分集刷新失败不阻断审批结果；面板重新进入时会再次拉取
  }
  if (detached) return
  panelKey.value += 1
  if (outcome.status === 'awaiting_approval' && outcome.interrupt) {
    const target = GATE_STAGE[outcome.interrupt.stage]
    if (target) {
      activeStage.value = target
      localStorage.setItem(storageKey.value, target)
    }
  }
}

async function startWorkflow(): Promise<void> {
  if (startingWorkflow.value || workflowBusy.value) return
  const confirmKey = workflow.value ? 'studio.workflow.restartConfirm' : 'studio.workflow.startConfirm'
  if (!(await confirm(t(confirmKey)))) return
  startingWorkflow.value = true
  try {
    const outcome = await startWorkflowApi(episodeId)
    await applyOutcome(outcome)
    if (outcome.status === 'awaiting_approval') gateOpen.value = true
  } catch {
    // 模型未配置、限流或校验失败等，错误提示由请求拦截器统一展示
    // 刷新工作流状态：失败会显示在流程条上并可重试，而不是停在旧状态
    await loadWorkflow()
  } finally {
    startingWorkflow.value = false
  }
}

async function retryFailedStage(): Promise<void> {
  if (retryingWorkflow.value || workflowBusy.value) return
  retryingWorkflow.value = true
  try {
    const outcome = await retryWorkflowApi(episodeId)
    await applyOutcome(outcome)
    if (outcome.status === 'awaiting_approval') gateOpen.value = true
    if (outcome.status === 'completed') {
      gateOpen.value = false
      ElMessage.success(t('studio.workflow.completedHint'))
    }
  } catch {
    await loadWorkflow()
  } finally {
    retryingWorkflow.value = false
  }
}

async function decideGate(action: WorkflowDecision, feedback: string): Promise<void> {
  if (workflowBusy.value) return
  workflowBusy.value = true
  workflowDecision.value = action
  try {
    const outcome = await resumeWorkflow(episodeId, action, feedback)
    await applyOutcome(outcome)
    if (outcome.status === 'completed') {
      gateOpen.value = false
      ElMessage.success(t('studio.workflow.completedHint'))
    }
  } catch {
    // 拦截器已提示失败原因；刷新工作流状态，若阶段失败则关闭闸门并显示失败提示
    await loadWorkflow()
  } finally {
    workflowBusy.value = false
    workflowDecision.value = null
  }
}

async function load() {
  phase.value = 'loading'
  try {
    const [, ep] = await Promise.all([store.getDrama(dramaId), store.getEpisode(episodeId)])
    if (detached) return
    if (ep.drama_id !== dramaId) throw new Error()
    phase.value = 'ready'
    void tasks.startPolling(dramaId, episodeId)
    void loadWorkflow()
  } catch {
    phase.value = 'failed'
  }
}
function locate(id: number) {
  requestedShot.value = id
  void goStage('storyboard')
}

// 步骤记忆：刷新页面后回到上次所在阶段
const storageKey = computed(() => `ai-drama:studio:${episodeId}:stage`)
onMounted(() => {
  const saved = (route.query.stage || localStorage.getItem(storageKey.value)) as StageId | null
  if (saved && stages.some((s) => s.id === saved)) activeStage.value = saved
  if (route.query.stage) {
    localStorage.setItem(storageKey.value, activeStage.value)
    void router.replace({ path: route.path })
  }
  void load()
})

async function goStage(id: StageId): Promise<void> {
  if (id !== 'script' && scriptPanel.value && !(await scriptPanel.value.canLeave())) return
  if (id !== 'export' && exportPanel.value && !(await exportPanel.value.canLeave())) return
  if (id !== 'storyboard') requestedShot.value = undefined
  activeStage.value = id
  localStorage.setItem(storageKey.value, id)
}
</script>

<template>
  <div class="studio">
    <header class="studio-header">
      <RouterLink to="/" :aria-label="t('home.title')"><BrandMark /></RouterLink>
      <el-button link :icon="ArrowLeft" :aria-label="t('studio.back')" @click="router.push('/drama/' + dramaId)">
        {{ t('studio.back') }}
      </el-button>
      <b class="studio-header__title">{{ store.currentDrama?.title }} · {{ t('studio.episodeNo', { n: store.currentEpisode?.episode_number ?? '?' }) }}</b>
      <nav class="studio-stages">
        <button v-for="(stage, i) in stages" :key="stage.id" class="studio-stage"
          :aria-current="activeStage === stage.id ? 'step' : undefined"
          :title="t(stage.descKey)" @click="goStage(stage.id)">
          <el-icon><component :is="icons[i]" /></el-icon>
          <span>{{ t('ui.' + labels[i]) }}</span>
          <small v-if="stage.id === 'videos' && tasks.activeCount">{{ tasks.activeCount }}</small>
        </button>
      </nav>
      <el-button link :icon="Setting" :aria-label="t('nav.settings')" @click="router.push('/settings')" />
    </header>
    <section v-if="phase === 'ready'" class="workflow-bar" :data-state="workflowStatus">
      <div class="workflow-bar__status">
        <el-icon class="workflow-bar__icon"><Connection /></el-icon>
        <div class="workflow-bar__text">
          <strong>{{ t('studio.workflow.title') }}</strong>
          <span v-if="awaitingGate" class="workflow-bar__hint">
            {{ t('studio.workflow.pending', { label: gateLabel(awaitingGate) }) }}<template v-if="awaitingGate.summary"> · {{ awaitingGate.summary }}</template>
          </span>
          <span v-else-if="workflow?.status === 'failed'" class="workflow-bar__hint">
            {{ t('studio.workflow.failed', { label: gateLabel({ stage: workflow.stage }), error: workflow.error || t('errors.networkError') }) }}
          </span>
          <span v-else-if="workflow?.status === 'completed'" class="workflow-bar__hint">
            {{ t('studio.workflow.completed') }}
          </span>
          <span v-else class="workflow-bar__hint">{{ t('studio.workflow.desc') }}</span>
        </div>
      </div>
      <div class="workflow-bar__actions">
        <el-button v-if="awaitingGate" type="warning" :icon="CircleCheck" @click="gateOpen = true">
          {{ t('studio.workflow.review') }}
        </el-button>
        <el-button
          v-else-if="!workflow"
          type="primary"
          :icon="MagicStick"
          :loading="startingWorkflow"
          @click="startWorkflow"
        >
          {{ startingWorkflow ? t('studio.workflow.starting') : t('studio.workflow.start') }}
        </el-button>
        <template v-else-if="workflow?.status === 'failed'">
          <el-button type="danger" :icon="RefreshRight" :loading="retryingWorkflow" @click="retryFailedStage">
            {{ retryingWorkflow ? t('studio.workflow.retrying') : t('studio.workflow.retry') }}
          </el-button>
          <el-button plain :icon="MagicStick" :loading="startingWorkflow" @click="startWorkflow">
            {{ t('studio.workflow.restart') }}
          </el-button>
        </template>
        <el-button v-else-if="workflow?.status === 'completed'" plain :icon="RefreshRight" :loading="startingWorkflow" @click="startWorkflow">
          {{ t('studio.workflow.restart') }}
        </el-button>
      </div>
    </section>
    <div v-if="phase === 'ready' && store.currentEpisode?.video_stale" class="stale-banner" role="status">
      {{ t('studio.videoStale') }}
    </div>
    <div v-if="phase === 'failed'" class="failure" role="alert">
      {{ t('ui.failed') }} <el-button @click="load">{{ t('common.retry') }}</el-button>
    </div>
    <div v-else-if="phase === 'loading'" class="page">{{ t('common.loading') }}</div>
    <main v-else class="studio-body" :class="{ editing: activeStage === 'storyboard' }">
      <ScriptPanel ref="scriptPanel" v-if="activeStage === 'script'" :key="'script-' + panelKey" :episode-id="episodeId" @next="goStage('assets')" />
      <AssetsPanel v-else-if="activeStage === 'assets'" :key="'assets-' + panelKey" :episode-id="episodeId" @next="goStage('storyboard')" />
      <StoryboardPanel
        :key="'storyboard-' + panelKey"
        :requested-shot="requestedShot"
        v-else-if="activeStage === 'storyboard'"
        :episode-id="episodeId"
        @prev="goStage('assets')"
        @next="goStage('videos')"
      />
      <VideosPanel v-else-if="activeStage === 'videos'" :key="'videos-' + panelKey" :episode-id="episodeId" @next="goStage('export')" />
      <ExportPanel v-else ref="exportPanel" :key="'export-' + panelKey" @locate="locate" :episode-id="episodeId" />
    </main>
    <WorkflowGate
      v-if="awaitingGate"
      v-model="gateOpen"
      :gate="awaitingGate"
      :busy="workflowBusy"
      :decision="workflowDecision"
      @decide="decideGate"
    />
  </div>
</template>
