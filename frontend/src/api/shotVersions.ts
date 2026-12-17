import request from './request'

export interface ShotVersion {
  id: number
  label: string | null
  created_at: string
  count: number
}

export function shotVersions(episodeId: number) {
  return request.get<unknown, ShotVersion[]>('/storyboards/versions', { params: { episode_id: episodeId } })
}

export function restoreShots(id: number) {
  return request.post<unknown, { episode_id: number; count: number }>(`/storyboards/versions/${id}/restore`)
}

export function imageOptions(dramaId: number) {
  return request.get<unknown, {id: number; name: string; url: string}[]>('/assets/images', { params: { drama_id: dramaId } })
}

export function captureFrame(storyboard_id: number, video_url: string, seconds: number) {
  return request.post<unknown, {id: number; name: string; url: string}>('/assets/frames', {
    storyboard_id, video_url, seconds,
  })
}
