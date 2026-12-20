<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  ElButton, ElDialog, ElForm, ElFormItem, ElInput, ElMessage, ElMessageBox,
  ElPagination, ElRadioButton, ElRadioGroup, ElSelect, ElOption, ElIcon,
} from 'element-plus'
import { Plus, Delete, Search, Film, Clock, Right, Upload } from '@element-plus/icons-vue'
import { useI18n } from '@/composables/useI18n'
import { useDramaStore } from '@/stores/drama'
import ImportDialog from '@/components/ImportDialog.vue'

const { t, locale } = useI18n()
const router = useRouter()
const store = useDramaStore()
const creating = ref(false)
const saving = ref(false)
const failed = ref(false)
const newTitle = ref('')
const aspectRatio = ref('16:9')
const importOpen = ref(false)
async function onImported(): Promise<void> {
  await store.loadDramas(1)
}

const recent = computed(() => !store.query && store.sort === 'recent' && store.page === 1
  ? store.dramas[0] : undefined)
const broken = ref(new Set<number>())
function openRecent() {
  const item = recent.value
  if (!item?.episode_id) return
  void router.push({
    path: '/studio/' + item.id + '/' + item.episode_id,
    query: item.shots ? { stage: 'storyboard' } : {},
  })
}
watch(() => [store.query, store.sort], (_, __, cleanup) => {
  const timer = setTimeout(() => void store.loadDramas(1), 250)
  cleanup(() => clearTimeout(timer))
})
onMounted(() => {
  void store.loadDramas()
})

async function createDrama(): Promise<void> {
  if (!newTitle.value.trim()) {
    ElMessage.warning(t('home.titleRequired'))
    return
  }
  if (saving.value) return
  saving.value = true
  failed.value = false
  try {
    const drama = await store.addDrama({ title: newTitle.value.trim(), aspect_ratio: aspectRatio.value })
    newTitle.value = ''
    creating.value = false
    ElMessage.success(t('home.created'))
    await router.push(`/drama/${drama.id}`)
  } catch {
    failed.value = true
  } finally {
    saving.value = false
  }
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
    <section v-if="recent && !store.listError" class="hero">
      <img v-if="recent.cover && !broken.has(recent.id)" :key="recent.cover" :src="recent.cover" alt="" @error="broken.add(recent.id)">
      <div class="info">
        <b class="line"><el-icon><Clock /></el-icon>{{ t('ui.recent') }}</b>
        <h1>{{ recent.title.split(' · ')[0] }} <small>{{ recent.title.split(' · ').slice(1).join(' · ') }}</small></h1>
        <div class="line">
          {{ recent.aspect_ratio }} <span> / </span>
          {{ recent.episode_id ? t('ui.count', { n: recent.episode_number, ready: recent.ready ?? 0, total: recent.shots ?? 0 }) : t('detail.empty') }}
          <template v-if="recent.seconds"><span> / </span>{{ recent.seconds }} s</template>
        </div>
        <p>{{ recent.description || t('home.subtitle') }}</p>
        <div class="line">
          <el-button v-if="recent.episode_id" type="primary" @click="openRecent">
            {{ t(recent.ready ? 'ui.review' : 'ui.resume') }}<el-icon class="el-icon--right"><Right /></el-icon>
          </el-button>
          <el-button @click="router.push('/drama/' + recent.id)">{{ t('ui.details') }}</el-button>
        </div>
      </div>
    </section>
    <header class="line tools">
      <h2>{{ t('home.title') }}</h2><span class="pill">{{ store.total }}</span>
      <span class="spacer" />
      <el-input v-model="store.query" :prefix-icon="Search" :placeholder="t('ui.search')" clearable />
      <el-select v-model="store.sort" :aria-label="t('ui.newest')">
        <el-option value="recent" :label="t('ui.newest')" />
        <el-option value="id" :label="t('ui.added')" />
        <el-option value="title" :label="t('ui.byTitle')" />
      </el-select>
      <el-button :icon="Upload" @click="importOpen = true">{{ t('import.entry') }}</el-button>
      <el-button type="primary" :icon="Plus" @click="creating = true">{{ t('home.new') }}</el-button>
    </header>
    <ImportDialog v-model="importOpen" @imported="onImported" />
    <el-dialog v-model="creating" :title="t('home.new')" width="min(420px, 94vw)" :close-on-click-modal="false"
      :show-close="!saving" :close-on-press-escape="!saving" @open="failed = false">
      <p v-if="failed" class="failure" role="alert">{{ t('ui.createFailed') }}</p>
      <el-form label-position="top" :disabled="saving" @submit.prevent>
        <el-form-item :label="t('home.titleLabel')">
          <el-input v-model="newTitle" :placeholder="t('home.titlePlaceholder')" @keyup.enter="createDrama" />
        </el-form-item>
        <el-form-item :label="t('home.ratio')">
          <el-radio-group v-model="aspectRatio">
            <el-radio-button value="16:9">16:9</el-radio-button>
            <el-radio-button value="9:16">9:16</el-radio-button>
          </el-radio-group>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :disabled="saving" @click="creating = false">{{ t('common.cancel') }}</el-button>
        <el-button type="primary" :loading="saving" @click="createDrama">{{ t('common.create') }}</el-button>
      </template>
    </el-dialog>

    <div v-if="store.listError" role="alert" class="failure">{{ t('ui.failed') }}
      <el-button @click="store.loadDramas()">{{ t('common.retry') }}</el-button>
    </div>
    <div v-else-if="store.loading && !store.dramas.length" class="empty-state">{{ t('common.loading') }}</div>
    <div v-else-if="!store.dramas.length" class="empty-state">{{ t(store.query ? 'ui.match' : 'home.empty') }}</div>
    <div class="card-grid" :aria-busy="store.loading">
      <article v-for="drama in store.dramas" :key="drama.id">
        <RouterLink :to="'/drama/' + drama.id" class="drama-card">
          <div class="cover">
            <img v-if="drama.cover && !broken.has(drama.id)" :src="drama.cover" alt="" loading="lazy" @error="broken.add(drama.id)">
            <el-icon v-else :size="38"><Film /></el-icon>
            <small>{{ drama.aspect_ratio }}</small>
          </div>
          <strong>{{ drama.title }}</strong>
          <div class="line meta">
            <span class="pill" :class="{ progress: drama.shots }">
              {{ drama.shots ? (drama.ready ?? 0) + ' / ' + drama.shots + ' ' + t('ui.board') : t('home.statusDraft') }}
            </span>
            {{ drama.total_episodes ?? 0 }} {{ t('home.episodes') }}
            <span class="spacer" />{{ new Date(drama.activity || drama.updated_at).toLocaleDateString(locale) }}
          </div>
        </RouterLink>
        <el-button link :icon="Delete" :aria-label="t('ui.remove', { name: drama.title })" @click="removeDrama(drama.id)" />
      </article>
    </div>
    <el-pagination v-if="store.total > 20" :current-page="store.page" :total="store.total"
      :page-size="20" layout="prev, pager, next" @current-change="store.loadDramas" />
  </div>
</template>

<style scoped>
.hero { position: relative; isolation: isolate; overflow: hidden; border-radius: 18px; margin-bottom: 34px;
  background: radial-gradient(ellipse at 83% 0%, #39334e, #171c27 75%); }
.hero img, .hero::after { position: absolute; inset: 0 0 0 auto; width: 76%; height: 100%; object-fit: cover; object-position: center 40%; z-index: -2; }
.hero::after { content: ''; z-index: -1; width: 100%; background: linear-gradient(90deg,#171c27 25%,#171c27b3 49%,transparent 82%), linear-gradient(0deg,#10131b80,transparent 45%); }
.info { padding: 42px 48px; max-width: 620px; }
.info b { color: var(--color-primary); letter-spacing: 1px; }
.info h1 { margin: 16px 0 8px; font-size: clamp(30px,3.5vw,48px); letter-spacing: 3px; overflow-wrap: anywhere; }
.info h1 small { font-size: .45em; font-weight: 500; color: #b8a7ff; }
.info p, strong { text-overflow: ellipsis; white-space: nowrap; overflow: hidden; }
.info p { color: #a6a5bb; margin: 12px 0 28px; }
.info .el-button { height: 44px; padding: 0 22px; }
.tools { margin-bottom: 22px; }
.tools h2 { font-size: 25px; margin: 0; }
.tools .el-input { width: 215px; }
.tools .el-select { width: 145px; }
.tools :deep(.el-select__wrapper), .tools .el-button,.tools .el-input { min-height: 40px; }
.card-grid { display: grid; grid-template-columns: repeat(3,minmax(0,1fr)); gap: 24px; margin-bottom: 20px; }
article { position: relative; border-radius: 14px; background: var(--color-surface); border: 1px solid var(--color-border); }
article:hover, article:focus-within { border-color: var(--color-primary); }
article .el-button { position: absolute; right: 10px; bottom: 53px; width: 36px; color: var(--color-muted); }
article .el-button:hover { color: #ff8d89; }
.drama-card { display: block; color: inherit; border-radius: inherit; overflow: hidden; }
.cover { position: relative; aspect-ratio: 2; display: grid; place-items: center; color: #9298a6; background: radial-gradient(#32353e,#202328); }
.cover img { position: absolute; width: 100%; height: 100%; object-fit: cover; }
.cover small { position: absolute; bottom: 12px; left: 14px; background: #0d0e13c9; padding: 3px 10px; border-radius: 5px; color: white; }
strong { display: block; margin: 16px 48px 12px 18px; font-size: 18px; }
.meta { margin: 0 18px 18px; color: var(--color-muted); font-size: 13px; }
.progress { color: #50c99b; background: #17302a; }
.empty-state { padding: 60px 0; text-align: center; color: var(--color-muted); }
@media(max-width:960px) { .card-grid { grid-template-columns: repeat(2,minmax(0,1fr)); } }
@media(max-width:760px) {
  .info { padding: 88px 20px 22px; }
  .hero img { width: 100%; }
  .hero::after { background: linear-gradient(0deg,#121215 5%,#101116bb 60%,transparent); }
  .tools .el-button { order: -1; }
  .tools h2,.tools .pill,.tools .spacer { order: -2; }
  .tools .el-input { width: calc(100% - 150px); }
  .tools .el-select { width: 138px; }
  .tools h2 { font-size: 20px; }
  .tools { gap: 10px; }
  .card-grid { grid-template-columns: minmax(0,1fr); gap: 16px; }
  .info .el-button { padding: 0 12px; }
}
</style>
