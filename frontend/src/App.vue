<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import en from 'element-plus/es/locale/lang/en'
import { useI18n } from '@/composables/useI18n'

const route = useRoute()
const { locale } = useI18n()

// 工作台占满整屏，其余页面用容器宽度
const isStudio = computed(() => route.name === 'episode-studio')

// Element Plus 的内置文案（分页、弹窗按钮、日期选择器等）跟随界面语言切换
const elementLocale = computed(() => (locale.value === 'zh' ? zhCn : en))
</script>

<template>
  <el-config-provider :locale="elementLocale">
    <div class="app-shell" :class="{ 'app-shell--full': isStudio }">
      <RouterView />
    </div>
  </el-config-provider>
</template>

<style scoped>
.app-shell {
  min-height: 100vh;
}
.app-shell--full {
  height: 100vh;
  overflow: hidden;
}
</style>
