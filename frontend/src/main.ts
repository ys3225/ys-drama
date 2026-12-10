import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import 'element-plus/dist/index.css'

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
// Element Plus 的内置文案在 App.vue 用 el-config-provider 跟随语言切换
app.use(ElementPlus)
app.mount('#app')
