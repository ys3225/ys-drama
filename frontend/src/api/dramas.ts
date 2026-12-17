import request from './request'

export interface Drama {
  id: number
  title: string
  description: string | null
  genre: string | null
  style: string | null
  aspect_ratio: string | null
  total_episodes: number | null
  status: string | null
  thumbnail: string | null
  cover?: string | null
  activity?: string
  episode_id?: number | null
  episode_number?: number | null
  shots?: number | null
  ready?: number | null
  seconds?: number | null
  created_at: string
  updated_at: string
}

export interface DramaCreate {
  title: string
  description?: string
  genre?: string
  aspect_ratio?: string
  total_episodes?: number
}

export interface DramaUpdate extends Partial<DramaCreate> {
  thumbnail?: string | null
  status?: string
}

export interface PageData<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export const listDramas = (page = 1, pageSize = 20, q = '', sort = 'recent') =>
  request.get<unknown, PageData<Drama>>('/dramas', { params: { page, page_size: pageSize, q, sort } })

export const getDrama = (id: number) => request.get<unknown, Drama>(`/dramas/${id}`)

export const createDrama = (payload: DramaCreate) =>
  request.post<unknown, Drama>('/dramas', payload)

export const updateDrama = (id: number, payload: DramaUpdate) =>
  request.put<unknown, Drama>(`/dramas/${id}`, payload)

export const deleteDrama = (id: number) =>
  request.delete<unknown, { id: number }>(`/dramas/${id}`)
