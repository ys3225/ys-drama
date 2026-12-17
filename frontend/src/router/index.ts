import { createRouter, createWebHistory } from 'vue-router'
import { i18n } from '@/locales'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      name: 'home',
      component: () => import('@/views/Home.vue'),
      meta: { titleKey: 'router.home' },
    },
    {
      path: '/drama/:id',
      name: 'drama-detail',
      component: () => import('@/views/DramaDetail.vue'),
      meta: { titleKey: 'router.dramaDetail' },
    },
    {
      path: '/studio/:dramaId/:episodeId',
      name: 'episode-studio',
      component: () => import('@/views/EpisodeStudio.vue'),
      meta: { titleKey: 'router.studio' },
    },
    {
      path: '/tasks',
      name: 'tasks',
      component: () => import('@/components/studio/VideosPanel.vue'),
      meta: { titleKey: 'ui.tasks' },
    },
    {
      path: '/settings',
      name: 'settings',
      component: () => import('@/views/Settings.vue'),
      meta: { titleKey: 'router.settings' },
    },
    {
      path: '/assets-library',
      name: 'assets-library',
      component: () => import('@/views/FeatureCenter.vue'),
      props: { mode: 'assets' },
      meta: { titleKey: 'feature.assetTitle' },
    },
    {
      path: '/exports',
      name: 'exports',
      component: () => import('@/views/FeatureCenter.vue'),
      props: { mode: 'exports' },
      meta: { titleKey: 'feature.exportTitle' },
    },
    {
      path: '/voiceover',
      name: 'voiceover',
      component: () => import('@/views/FeatureCenter.vue'),
      props: { mode: 'voiceover' },
      meta: { titleKey: 'feature.voiceTitle' },
    },
  ],
})

router.afterEach((to) => {
  // 标题也走词条：切语言后重新进入页面即生效，不留硬编码中文
  const key = typeof to.meta.titleKey === 'string' ? to.meta.titleKey : 'router.home'
  document.title = `${i18n.global.t(key)} · ${i18n.global.t('app.name')}`
})

export default router
