<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ArrowLeft, Plus, Delete } from '@element-plus/icons-vue'
import { useI18n } from '@/composables/useI18n'
import { useDramaStore } from '@/stores/drama'

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const store = useDramaStore()
const dramaId = Number(route.params.id)
const creating = ref(false)
const newEpisodeTitle = ref('')

onMounted(() => {
  void store.getDrama(dramaId)
  void store.loadEpisodes(dramaId)
})

async function createEpisode(): Promise<void> {
  if (!newEpisodeTitle.value.trim()) {
    ElMessage.warning(t('detail.titleRequired'))
    return
  }
  creating.value = false
  await store.addEpisode({
    drama_id: dramaId,
    episode_number: store.episodes.length + 1,
    title: newEpisodeTitle.value.trim(),
  })
  newEpisodeTitle.value = ''
  ElMessage.success(t('detail.created'))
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
      <el-button type="primary" :icon="Plus" @click="creating = true">{{ t('detail.newEpisode') }}</el-button>
    </header>

    <el-dialog v-model="creating" :title="t('detail.newEpisode')" width="420px">
      <el-form label-position="top">
        <el-form-item :label="t('detail.titleLabel')">
          <el-input v-model="newEpisodeTitle" :placeholder="t('detail.titlePlaceholder')" @keyup.enter="createEpisode" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="creating = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" @click="createEpisode">{{ t('common.create') }}</el-button>
      </template>
    </el-dialog>

    <h3 style="margin: 16px 0">{{ t('detail.episodes') }}</h3>
    <div v-if="store.episodes.length === 0" class="empty-state">{{ t('detail.empty') }}</div>
    <el-card v-for="ep in store.episodes" :key="ep.id" shadow="hover" class="episode-card">
      <div class="episode-row">
        <div>
          <strong>{{ t('detail.episodeLabel', { n: ep.episode_number }) }} · {{ ep.title }}</strong>
          <p class="episode-sub">
            {{ ep.script_content ? t('detail.hasScript') : t('detail.noScript') }} · {{ ep.status }}
          </p>
        </div>
        <div class="episode-actions">
          <el-button type="primary" @click="router.push(`/studio/${dramaId}/${ep.id}`)">
            {{ t('detail.enterStudio') }}
          </el-button>
          <el-button link :icon="Delete" @click="removeEpisode(ep.id)" />
        </div>
      </div>
    </el-card>
  </div>
</template>

<style scoped>
.episode-card { margin-bottom: 12px; }
.episode-row { display: flex; justify-content: space-between; align-items: center; }
.episode-actions { display: flex; align-items: center; gap: 8px; }
.episode-sub { color: var(--color-muted); font-size: 12px; margin: 4px 0 0; }
.empty-state { padding: 40px; text-align: center; color: var(--color-muted); }
</style>
