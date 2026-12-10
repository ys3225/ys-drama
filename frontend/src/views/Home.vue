<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Delete, Setting } from '@element-plus/icons-vue'
import { useI18n } from '@/composables/useI18n'
import { useDramaStore } from '@/stores/drama'

const { t } = useI18n()
const router = useRouter()
const store = useDramaStore()
const creating = ref(false)
const newTitle = ref('')

onMounted(() => {
  void store.loadDramas()
})

async function createDrama(): Promise<void> {
  if (!newTitle.value.trim()) {
    ElMessage.warning(t('home.titleRequired'))
    return
  }
  creating.value = false
  const drama = await store.addDrama({ title: newTitle.value.trim() })
  newTitle.value = ''
  ElMessage.success(t('home.created'))
  await router.push(`/drama/${drama.id}`)
}

async function removeDrama(id: number): Promise<void> {
  try {
    await ElMessageBox.confirm(t('home.deleteConfirm'), t('common.tip'), { type: 'warning' })
    await store.deleteDrama(id)
    ElMessage.success(t('home.deleted'))
  } catch {
    // 用户取消
  }
}
</script>

<template>
  <div class="page">
    <header class="page-header">
      <div>
        <h1>{{ t('home.title') }}</h1>
        <p class="page-subtitle">{{ t('home.subtitle') }}</p>
      </div>
      <div class="header-actions">
        <el-button :icon="Setting" @click="router.push('/settings')">{{ t('nav.settings') }}</el-button>
        <el-button type="primary" :icon="Plus" @click="creating = true">{{ t('home.new') }}</el-button>
      </div>
    </header>

    <el-dialog v-model="creating" :title="t('home.new')" width="420px">
      <el-form label-position="top">
        <el-form-item :label="t('home.titleLabel')">
          <el-input v-model="newTitle" :placeholder="t('home.titlePlaceholder')" @keyup.enter="createDrama" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="creating = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" @click="createDrama">{{ t('common.create') }}</el-button>
      </template>
    </el-dialog>

    <div v-if="store.loading" class="empty-state">{{ t('common.loading') }}</div>
    <div v-else-if="store.dramas.length === 0" class="empty-state">{{ t('home.empty') }}</div>
    <div v-else class="card-grid">
      <el-card
        v-for="drama in store.dramas"
        :key="drama.id"
        shadow="hover"
        class="drama-card"
        @click="router.push(`/drama/${drama.id}`)"
      >
        <template #header>
          <div class="card-header">
            <span class="drama-title">{{ drama.title }}</span>
            <el-button link :icon="Delete" @click.stop="removeDrama(drama.id)" />
          </div>
        </template>
        <p class="drama-desc">{{ drama.description || t('home.noDescription') }}</p>
        <div class="drama-meta">
          <el-tag size="small" :type="drama.status === 'draft' ? 'info' : 'success'">
            {{ drama.status === 'draft' ? t('home.statusDraft') : drama.status }}
          </el-tag>
          <span>{{ drama.total_episodes || 0 }} {{ t('home.episodes') }}</span>
        </div>
      </el-card>
    </div>
  </div>
</template>

<style scoped>
.header-actions { display: flex; gap: 8px; }
.drama-card { cursor: pointer; }
.card-header { display: flex; justify-content: space-between; align-items: center; }
.drama-title { font-weight: 600; }
.drama-desc { color: var(--color-muted); font-size: 13px; min-height: 40px; }
.drama-meta { display: flex; justify-content: space-between; align-items: center; font-size: 12px; color: var(--color-muted); }
.empty-state { padding: 60px 0; text-align: center; color: var(--color-muted); }
</style>
