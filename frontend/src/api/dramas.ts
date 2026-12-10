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
  created_at: string
  updated_at: string
}

export interface DramaCreate {
  title: string
  description?: string
  genre?: string
  total_episodes?: number
}

export interface DramaUpdate extends Partial<DramaCreate> {
  status?: string
  thumbnail?: string
}

export interface PageData<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

export const listDramas = (page = 1, pageSize = 20) =>
  request.get<unknown, PageData<Drama>>('/dramas', { params: { page, page_size: pageSize } })

export const getDrama = (id: number) => request.get<unknown, Drama>(`/dramas/${id}`)

export const createDrama = (payload: DramaCreate) =>
  request.post<unknown, Drama>('/dramas', payload)

export const updateDrama = (id: number, payload: DramaUpdate) =>
  request.put<unknown, Drama>(`/dramas/${id}`, payload)

export const deleteDrama = (id: number) =>
  request.delete<unknown, { id: number }>(`/dramas/${id}`)
