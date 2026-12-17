import { createApp } from 'vue'
import { createPinia } from 'pinia'
import { ElLoading } from 'element-plus'
import 'element-plus/dist/index.css'
import 'element-plus/theme-chalk/dark/css-vars.css'
document.documentElement.classList.add('dark')

import App from './App.vue'
import router from './router'
import { applyDocumentLocale, i18n, initialLocale } from './locales'
import './styles/main.css'
import './styles/studio.css'

applyDocumentLocale(initialLocale())

const app = createApp(App)
app.use(createPinia())
app.use(router)
app.use(i18n)
// 各页面自行导入所需组件，只有通用的 v-loading 指令在这里注册。
app.use(ElLoading)
app.mount('#app')
