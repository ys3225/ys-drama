import { defineStore } from 'pinia'
import { ref } from 'vue'
import * as dramaApi from '@/api/dramas'
import type { Drama, DramaCreate, DramaUpdate } from '@/api/dramas'
import * as episodeApi from '@/api/episodes'
import type { Episode, EpisodeCreate, EpisodeUpdate } from '@/api/episodes'

export const useDramaStore = defineStore('drama', () => {
  const dramas = ref<Drama[]>([])
  const page = ref(1)
  const total = ref(0)
  const episodes = ref<Episode[]>([])
  const currentDrama = ref<Drama | null>(null)
  const currentEpisode = ref<Episode | null>(null)
  const loading = ref(false)
  let dramaRequest = 0
  let episodeRequest = 0
  let listRequest = 0
  let listedDramaId: number | undefined

  const query = ref('')
  const sort = ref('recent')
  const listError = ref(false)
  let libraryRequest = 0
  async function loadDramas(next = page.value): Promise<void> {
    const request = ++libraryRequest
    listError.value = false
    loading.value = true
    try {
      const data = await dramaApi.listDramas(next, 20, query.value, sort.value)
      if (request !== libraryRequest) return
      total.value = data.total
      page.value = next
      dramas.value = data.items
    } catch {
      if (request === libraryRequest) listError.value = true
    } finally {
      if (request === libraryRequest) loading.value = false
    }
  }

  async function getDrama(id: number): Promise<Drama> {
    const request = ++dramaRequest
    if (currentDrama.value?.id !== id) currentDrama.value = null
    const drama = await dramaApi.getDrama(id)
    if (request === dramaRequest) currentDrama.value = drama
    return drama
  }

  async function addDrama(payload: DramaCreate): Promise<Drama> {
    const created = await dramaApi.createDrama(payload)
    dramas.value.unshift(created)
    return created
  }

  async function updateDrama(id: number, payload: DramaUpdate): Promise<Drama> {
    const updated = await dramaApi.updateDrama(id, payload)
    const index = dramas.value.findIndex((d) => d.id === id)
    if (index >= 0) dramas.value[index] = { ...dramas.value[index], ...updated, cover: updated.thumbnail }
    if (currentDrama.value?.id === id) currentDrama.value = updated
    return updated
  }

  async function deleteDrama(id: number): Promise<void> {
    await dramaApi.deleteDrama(id)
    await loadDramas(dramas.value.length === 1 ? Math.max(1, page.value - 1) : page.value)
  }

  async function loadEpisodes(dramaId: number): Promise<Episode[]> {
    const request = ++listRequest
    if (listedDramaId !== dramaId) episodes.value = []
    listedDramaId = dramaId
    const data = await episodeApi.listEpisodes(dramaId)
    if (request === listRequest) episodes.value = data.items
    return data.items
  }

  async function getEpisode(id: number): Promise<Episode> {
    const request = ++episodeRequest
    if (currentEpisode.value?.id !== id) currentEpisode.value = null
    const episode = await episodeApi.getEpisode(id)
    if (request === episodeRequest) currentEpisode.value = episode
    return episode
  }

  async function addEpisode(payload: EpisodeCreate): Promise<Episode> {
    const created = await episodeApi.createEpisode(payload)
    if (listedDramaId === created.drama_id && !episodes.value.some(ep => ep.id === created.id)) {
      episodes.value.push(created)
    }
    return created
  }

  async function updateEpisode(id: number, payload: EpisodeUpdate): Promise<Episode> {
    const updated = await episodeApi.updateEpisode(id, payload)
    const index = episodes.value.findIndex((e) => e.id === id)
    if (index >= 0) episodes.value[index] = updated
    if (currentEpisode.value?.id === id) {
      episodeRequest++
      currentEpisode.value = updated
    }
    return updated
  }

  async function deleteEpisode(id: number): Promise<void> {
    await episodeApi.deleteEpisode(id)
    episodes.value = episodes.value.filter((e) => e.id !== id)
  }

  async function saveScript(id: number, scriptContent: string): Promise<Episode> {
    return updateEpisode(id, { script_content: scriptContent })
  }

  async function saveContent(id: number, content: string): Promise<Episode> {
    return updateEpisode(id, { content })
  }

  return {
    dramas,
    query, sort, listError,
    page,
    total,
    episodes,
    currentDrama,
    currentEpisode,
    loading,
    loadDramas,
    getDrama,
    addDrama,
    updateDrama,
    deleteDrama,
    loadEpisodes,
    getEpisode,
    addEpisode,
    updateEpisode,
    deleteEpisode,
    saveScript,
    saveContent,
  }
})
