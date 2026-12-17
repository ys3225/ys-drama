<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import BrandMark from '@/components/BrandMark.vue'
import { Film, Setting, List } from '@element-plus/icons-vue'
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

// Element Plus 的内置文案（分页、弹窗按钮、日期选择器等）跟随界面语言切换
const elementLocale = computed(() => (locale.value === 'zh' ? zhCn : en))
</script>

<template>
  <el-config-provider :locale="elementLocale">
    <div v-if="opened" v-show="phase === 'ready'" class="app-shell" :class="{ 'app-shell--full': isStudio }">
      <header v-if="!isStudio" class="shell-nav">
        <RouterLink to="/" class="wordmark"><BrandMark />{{ t('ui.brand') }}</RouterLink>
        <RouterLink to="/" :class="{ here: route.name === 'drama-detail' }"><Film />{{ t('home.title') }}</RouterLink>
        <RouterLink to="/tasks"><List />{{ t('ui.tasks') }}</RouterLink>
        <RouterLink to="/settings" class="settings-link"><Setting />{{ t('nav.settings') }}</RouterLink>
        <el-button v-if="enabled" text class="logout" :loading="busy" @click="signOut">{{ t('access.logout') }}</el-button>
      </header>
      <RouterView :key="route.path" />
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
</style>
