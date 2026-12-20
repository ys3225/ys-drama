import request from './request'

export interface Episode {
  id: number
  drama_id: number
  episode_number: number
  title: string
  content: string | null
  script_content: string | null
  description: string | null
  duration: number | null
  status: string | null
  video_url: string | null
  thumbnail: string | null
  image_config_id: number | null
  video_config_id: number | null
  resolution: string | null
  video_stale?: boolean
  created_at: string
  updated_at: string
}

export interface EpisodeCreate {
  drama_id: number
  episode_number: number
  title: string
  content?: string
  script_content?: string
}

export interface EpisodeUpdate extends Partial<Omit<EpisodeCreate, 'drama_id'>> {
  image_config_id?: number | null
  video_config_id?: number | null
  resolution?: string
  video_url?: string
  status?: string
}

export const listEpisodes = (dramaId?: number) =>
  request.get<unknown, { items: Episode[]; total: number }>('/episodes', {
    params: dramaId ? { drama_id: dramaId } : {},
  })

export const getEpisode = (id: number) => request.get<unknown, Episode>(`/episodes/${id}`)

export const createEpisode = (payload: EpisodeCreate) =>
  request.post<unknown, Episode>('/episodes', payload)

export const updateEpisode = (id: number, payload: EpisodeUpdate) =>
  request.put<unknown, Episode>(`/episodes/${id}`, payload)

export const deleteEpisode = (id: number) =>
  request.delete<unknown, { id: number }>(`/episodes/${id}`)
