import { defineStore } from 'pinia'
import { ref } from 'vue'
import * as dramaApi from '@/api/dramas'
import type { Drama, DramaCreate, DramaUpdate } from '@/api/dramas'
import * as episodeApi from '@/api/episodes'
import type { Episode, EpisodeCreate, EpisodeUpdate } from '@/api/episodes'

export const useDramaStore = defineStore('drama', () => {
  const dramas = ref<Drama[]>([])
  const episodes = ref<Episode[]>([])
  const currentDrama = ref<Drama | null>(null)
  const currentEpisode = ref<Episode | null>(null)
  const loading = ref(false)

  async function loadDramas(): Promise<void> {
    loading.value = true
    try {
      const data = await dramaApi.listDramas()
      dramas.value = data.items
    } finally {
      loading.value = false
    }
  }

  async function getDrama(id: number): Promise<Drama> {
    const drama = await dramaApi.getDrama(id)
    currentDrama.value = drama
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
    if (index >= 0) dramas.value[index] = updated
    if (currentDrama.value?.id === id) currentDrama.value = updated
    return updated
  }

  async function deleteDrama(id: number): Promise<void> {
    await dramaApi.deleteDrama(id)
    dramas.value = dramas.value.filter((d) => d.id !== id)
  }

  async function loadEpisodes(dramaId: number): Promise<Episode[]> {
    const data = await episodeApi.listEpisodes(dramaId)
    episodes.value = data.items
    return data.items
  }

  async function getEpisode(id: number): Promise<Episode> {
    const episode = await episodeApi.getEpisode(id)
    currentEpisode.value = episode
    return episode
  }

  async function addEpisode(payload: EpisodeCreate): Promise<Episode> {
    const created = await episodeApi.createEpisode(payload)
    episodes.value.push(created)
    return created
  }

  async function updateEpisode(id: number, payload: EpisodeUpdate): Promise<Episode> {
    const updated = await episodeApi.updateEpisode(id, payload)
    const index = episodes.value.findIndex((e) => e.id === id)
    if (index >= 0) episodes.value[index] = updated
    if (currentEpisode.value?.id === id) currentEpisode.value = updated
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
