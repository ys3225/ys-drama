import { ref } from 'vue'
import axios from 'axios'
import { listStoryboards, reviewStoryboards, type Storyboard, type StoryboardReview } from '@/api/storyboards'

export function useShotReview(episodeId: number) {
  const boards = ref<Storyboard[]>([])
  const review = ref<StoryboardReview | null>(null)
  const loading = ref(true)
  const errorKey = ref('')
  let revision = 0

  async function reload() {
    const request = ++revision
    loading.value = true
    errorKey.value = ''
    review.value = null
    let listed = false
    try {
      const list = await listStoryboards(episodeId)
      if (request !== revision) return
      boards.value = list
      listed = true
      if (!list.length) return
      const result = await reviewStoryboards(episodeId)
      if (!Array.isArray(result?.warnings) || !Array.isArray(result?.blockers)) throw new Error()
      if (request === revision) review.value = result
    } catch (error) {
      if (request !== revision) return
      const status = axios.isAxiosError(error) && error.response?.status
      errorKey.value = !listed ? 'ui.failed' : status === 422 || status === 404 ? 'ui.verify' : 'ui.offline'
    } finally {
      if (request === revision) loading.value = false
    }
  }
  return { boards, review, loading, errorKey, reload }
}
