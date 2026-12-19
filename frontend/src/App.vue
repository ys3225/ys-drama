<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import BrandMark from '@/components/BrandMark.vue'
import axios from 'axios'
import { ElButton, ElCard, ElConfigProvider, ElInput, ElMessage } from 'element-plus'
import { useRoute } from 'vue-router'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import en from 'element-plus/es/locale/lang/en'
import { useI18n } from '@/composables/useI18n'
import { useTaskStore } from '@/stores/task'

const route = useRoute()
const tasks = useTaskStore()
const { locale, t } = useI18n()
const phase = ref<'checking' | 'ready' | 'login' | 'offline'>('checking')
const password = ref('')
const enabled = ref(false)
const busy = ref(false)
const message = ref('')
const opened = ref(false)

async function checkSession() {
  phase.value = 'checking'
  try {
    const { data } = await axios.get('/api/v1/access/session', { timeout: 8000 })
    enabled.value = data.data.enabled
    phase.value = data.data.authenticated ? 'ready' : 'login'
    if (data.data.authenticated) {
      opened.value = true
      tasks.setPollingPaused(false)
    }
  } catch {
    phase.value = 'offline'
  }
}

async function signIn() {
  if (busy.value || !password.value) return
  busy.value = true
  try {
    await axios.post('/api/v1/access/login', { password: password.value }, { timeout: 8000 })
    password.value = ''
    message.value = ''
    await checkSession()
    if (phase.value !== 'ready') message.value = t('access.secure')
  } catch (e) {
    message.value = axios.isAxiosError(e) && e.response?.status === 401
      ? t('access.denied') : t('access.unavailable')
  } finally {
    busy.value = false
  }
}

async function signOut() {
  if (busy.value) return
  busy.value = true
  try {
    // 会话已失效时退出也已完成，仍清空工作台的本地状态。
    await axios.post('/api/v1/access/logout', null, {
      timeout: 8000,
      validateStatus: (status) => (status >= 200 && status < 300) || status === 401,
    })
    window.location.reload()
  } catch {
    ElMessage.error(t('access.unavailable'))
  } finally {
    busy.value = false
  }
}

function expired() {
  if (phase.value !== 'ready') return
  tasks.setPollingPaused(true)
  message.value = t('errors.sessionExpired')
  phase.value = 'login'
}
onMounted(() => {
  window.addEventListener('studio-expired', expired)
  void checkSession()
})
onUnmounted(() => window.removeEventListener('studio-expired', expired))

// 工作台占满整屏，其余页面用容器宽度
const isStudio = computed(() => route.name === 'episode-studio')

// 面包屑：工作空间 → 当前页面（标题取自路由 meta，跟随 i18n）
const crumb = computed(() => {
  const key = typeof route.meta.titleKey === 'string' ? route.meta.titleKey : 'router.home'
  return t(key)
})

// Element Plus 的内置文案（分页、弹窗按钮、日期选择器等）跟随界面语言切换
const elementLocale = computed(() => (locale.value === 'zh' ? zhCn : en))
</script>

<template>
  <el-config-provider :locale="elementLocale">
    <div v-if="opened" v-show="phase === 'ready'" class="app-shell" :class="{ 'app-shell--full': isStudio }">
      <aside class="sidebar">
        <RouterLink to="/" class="brand">
          <BrandMark />
          <span class="brand-text">
            <strong>{{ t('app.name') }}</strong>
            <span>{{ t('ui.brand') }}</span>
          </span>
        </RouterLink>

        <nav class="workspace-nav" aria-label="workspace">
          <section class="nav-section">
            <div class="nav-title">{{ t('nav.workspace') }}</div>
            <div class="workspace-links">
              <RouterLink to="/" class="nav-item" :class="{ active: route.name === 'drama-detail' || route.name === 'home' }">
                {{ t('home.title') }}
              </RouterLink>
              <RouterLink to="/tasks" class="nav-item" :class="{ active: route.name === 'tasks' }">
                {{ t('ui.tasks') }}
              </RouterLink>
            </div>
          </section>

          <section class="nav-section">
            <div class="nav-title">{{ t('nav.resources') }}</div>
            <div class="workspace-links">
              <RouterLink to="/assets-library" class="nav-item" :class="{ active: route.name === 'assets-library' }">
                {{ t('feature.assetTitle') }}
              </RouterLink>
              <RouterLink to="/voiceover" class="nav-item" :class="{ active: route.name === 'voiceover' }">
                {{ t('feature.voiceTitle') }}
              </RouterLink>
              <RouterLink to="/exports" class="nav-item" :class="{ active: route.name === 'exports' }">
                {{ t('feature.exportTitle') }}
              </RouterLink>
            </div>
          </section>

          <section class="nav-section">
            <div class="nav-title">{{ t('nav.system') }}</div>
            <div class="workspace-links">
              <RouterLink to="/settings" class="nav-item" :class="{ active: route.name === 'settings' }">
                {{ t('nav.settings') }}
              </RouterLink>
            </div>
          </section>
        </nav>

        <div class="sidebar-bottom">
          <div><span class="status-dot" />{{ t('nav.localEnv') }}</div>
          <el-button v-if="enabled" text class="logout" :loading="busy" @click="signOut">{{ t('access.logout') }}</el-button>
        </div>
      </aside>

      <div class="app-main">
        <div class="topbar">
          <div class="breadcrumb">{{ t('nav.workspace') }}<span class="slash">/</span>{{ crumb }}</div>
          <div class="env"><span class="status-dot" />{{ t('nav.localEnv') }}</div>
        </div>
        <RouterView :key="route.path" />
      </div>
    </div>
    <main v-if="phase !== 'ready'" class="access">
      <el-card class="login">
        <h2>{{ t('app.name') }}</h2>
        <form v-if="phase === 'login'" @submit.prevent="signIn">
          <el-input v-model="password" type="password" autocomplete="current-password"
            :placeholder="t('access.password')" show-password />
          <p v-if="message" role="alert">{{ message }}</p>
          <el-button type="primary" native-type="submit" :loading="busy">{{ t('access.login') }}</el-button>
        </form>
        <template v-else-if="phase === 'offline'">
          <p>{{ t('access.unavailable') }}</p>
          <el-button @click="checkSession">{{ t('access.retry') }}</el-button>
        </template>
        <p v-else>{{ t('common.loading') }}</p>
      </el-card>
    </main>
  </el-config-provider>
</template>

<style scoped>
.access { display: grid; place-items: center; min-height: 100vh; padding: 20px; }
.login { width: min(360px, 100%); }
.login h2 { margin: 0 0 20px; }
.login button { margin-top: 16px; width: 100%; }
.logout { display: flex; margin: 0; }
.app-shell {
  min-height: 100dvh;
}
.app-shell--full {
  height: 100dvh;
  overflow: hidden;
}
/* 工作台自身全屏，需扣掉顶部面包屑条的高度，避免纵向溢出 */
.app-shell--full :deep(.studio) {
  height: calc(100dvh - 60px);
}
@media(max-width:900px) {
  .app-shell--full { height: auto; overflow: visible; }
  .app-shell--full :deep(.studio) { height: calc(100dvh - 130px); }
}
</style>
