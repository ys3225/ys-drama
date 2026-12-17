import { fileURLToPath, URL } from 'node:url'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 开发期把 API 与静态资源代理到后端，前端只认同源相对路径
const apiOrigin = process.env.STUDIO_API_ORIGIN || 'http://127.0.0.1:5679'

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    host: '127.0.0.1',
    port: 3013,
    proxy: {
      '/api': {
        target: apiOrigin,
        changeOrigin: true,
      },
      '/static': {
        target: apiOrigin,
        changeOrigin: true,
      },
    },
  },
})
