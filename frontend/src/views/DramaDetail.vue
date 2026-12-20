<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ElButton, ElCard, ElDialog, ElForm, ElFormItem, ElInput, ElMessage, ElMessageBox,
} from 'element-plus'
import { imageOptions } from '@/api/shotVersions'
import { ArrowLeft, Plus, Delete, Upload } from '@element-plus/icons-vue'
import { useI18n } from '@/composables/useI18n'
import { useDramaStore } from '@/stores/drama'
import ImportDialog from '@/components/ImportDialog.vue'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const store = useDramaStore()
const dramaId = Number(route.params.id)
const creating = ref(false)
const saving = ref(false)
const failed = ref(false)
const newEpisodeTitle = ref('')
const importOpen = ref(false)
async function onImported(): Promise<void> {
  await load()
}

const coverOpen = ref(false)
const choices = ref<Awaited<ReturnType<typeof imageOptions>>>([])
const cover = ref<string | null>(null)
async function selectCover() {
  saving.value = true
  try {
    choices.value = await imageOptions(dramaId)
    cover.value = store.currentDrama?.thumbnail ?? null
    coverOpen.value = true
  } catch {
    ElMessage.error(t('ui.unavailable'))
  } finally {
    saving.value = false
  }
}
async function saveCover() {
  if (saving.value) return
  saving.value = true
  try {
    await store.updateDrama(dramaId, { thumbnail: cover.value })
    coverOpen.value = false
    ElMessage.success(t('studio.saved'))
  } catch {
    ElMessage.error(t('common.failed'))
  } finally {
    saving.value = false
  }
}
const loading = ref(true)
const unavailable = ref(false)
async function load() {
  loading.value = true
  unavailable.value = false
  try {
    await Promise.all([store.getDrama(dramaId), store.loadEpisodes(dramaId)])
  } catch {
    unavailable.value = true
  } finally {
    loading.value = false
  }
}
onMounted(load)

async function createEpisode(): Promise<void> {
  if (!newEpisodeTitle.value.trim()) {
    ElMessage.warning(t('detail.titleRequired'))
    return
  }
  if (saving.value) return
  saving.value = true
  failed.value = false
  try {
    await store.addEpisode({
      drama_id: dramaId,
      episode_number: store.episodes.reduce((max, ep) => Math.max(max, ep.episode_number), 0) + 1,
      title: newEpisodeTitle.value.trim(),
    })
    newEpisodeTitle.value = ''
    creating.value = false
    ElMessage.success(t('detail.created'))
  } catch {
    failed.value = true
  } finally {
    saving.value = false
  }
}

async function removeEpisode(id: number): Promise<void> {
  try {
    await ElMessageBox.confirm(t('detail.deleteConfirm'), t('common.tip'), { type: 'warning' })
    await store.deleteEpisode(id)
  } catch {
    // 用户取消
  }
}
</script>

<template>
  <div class="page">
    <el-button link :icon="ArrowLeft" @click="router.push('/')">{{ t('detail.back') }}</el-button>
    <header class="page-header" style="margin-top: 12px">
      <div>
        <h1>{{ store.currentDrama?.title ?? t('detail.fallbackTitle') }}</h1>
        <p class="page-subtitle">{{ store.currentDrama?.description }}</p>
      </div>
      <div class="line">
      <el-button :disabled="loading || unavailable || saving" :icon="Upload" @click="importOpen = true">{{ t('import.entryDrama') }}</el-button>
      <el-button :disabled="loading || unavailable || saving" @click="selectCover">{{ t('ui.cover') }}</el-button>
      <el-button type="primary" :disabled="loading || unavailable || saving" :icon="Plus" @click="creating = true">{{ t('detail.newEpisode') }}</el-button>
      </div>
    </header>
    <ImportDialog v-model="importOpen" :preset-drama-id="dramaId" @imported="onImported" />
    <el-dialog v-model="coverOpen" :title="t('ui.cover')" width="840px">
      <p>{{ t('ui.pick') }}</p>
      <div class="covers">
        <button :aria-pressed="!cover" @click="cover = null">{{ t('ui.autoCover') }}</button>
        <button v-for="item in choices" :key="item.id" :aria-pressed="cover === item.url" @click="cover = item.url">
          <img :src="item.url" loading="lazy" :alt="item.name">
        </button>
      </div>
      <template #footer>
        <el-button :disabled="saving" @click="coverOpen = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="saving" @click="saveCover">{{ t('common.save') }}</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="creating" :title="t('detail.newEpisode')" width="min(420px, 94vw)" :close-on-click-modal="false"
      :show-close="!saving" :close-on-press-escape="!saving" @open="failed = false">
      <p v-if="failed" class="failure" role="alert">{{ t('ui.createFailed') }}</p>
      <el-form label-position="top" :disabled="saving" @submit.prevent>
        <el-form-item :label="t('detail.titleLabel')">
          <el-input v-model="newEpisodeTitle" :placeholder="t('detail.titlePlaceholder')" @keyup.enter="createEpisode" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="saving" @click="creating = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="saving" @click="createEpisode">{{ t('common.create') }}</el-button>
      </template>
    </el-dialog>

    <h3 style="margin: 16px 0">{{ t('detail.episodes') }}</h3>
    <div v-if="unavailable" role="alert" class="failure">{{ t('ui.failed') }}
      <el-button @click="load">{{ t('common.retry') }}</el-button>
    </div>
    <div v-else-if="loading">{{ t('common.loading') }}</div>
    <div v-else-if="store.episodes.length === 0" class="empty-state">{{ t('detail.empty') }}</div>
    <el-card v-for="ep in store.episodes" :key="ep.id" shadow="hover" class="episode-card">
      <div class="episode-row">
        <div>
          <strong>{{ t('detail.episodeLabel', { n: ep.episode_number }) }} · {{ ep.title }}</strong>
          <p class="episode-sub">
            {{ ep.script_content ? t('detail.hasScript') : t('detail.noScript') }} · {{ ep.resolution || store.currentDrama?.aspect_ratio }}
          </p>
        </div>
        <div class="episode-actions">
          <el-button type="primary" @click="router.push(`/studio/${dramaId}/${ep.id}`)">
            {{ t('detail.enterStudio') }}
          </el-button>
          <el-button link :aria-label="t('ui.remove', { name: ep.title })" :icon="Delete" @click="removeEpisode(ep.id)" />
        </div>
      </div>
    </el-card>
  </div>
</template>

<style scoped>
.covers { display:grid; grid-template-columns:repeat(auto-fit,minmax(128px,1fr)); gap:10px; max-height:54vh; overflow:auto; }
.covers button { background:#121317; border:2px solid transparent; padding:0; overflow:hidden; aspect-ratio:1.7; max-height:150px; border-radius:7px; }
.covers img { width:100%; height:100%; display:block; object-fit:cover; }
.covers [aria-pressed=true] { border-color:var(--color-primary); }
.episode-card { margin-bottom: 12px; }
.episode-row { display: flex; flex-wrap: wrap; gap: 12px; overflow-wrap: anywhere; justify-content: space-between; align-items: center; }
.episode-actions { display: flex; align-items: center; gap: 8px; }
.episode-sub { color: var(--color-muted); font-size: 12px; margin: 4px 0 0; }
.empty-state { padding: 40px; text-align: center; color: var(--color-muted); }
</style>
