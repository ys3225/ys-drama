import request from './request'

export interface CharacterAsset {
  id: number
  name: string
  role: string | null
  appearance: string | null
  styling: string | null
  image_url: string | null
}

export interface SceneAsset {
  id: number
  location: string
  time: string
  prompt: string
  lighting: string | null
  image_url: string | null
}

export interface PropAsset {
  id: number
  name: string
  type: string | null
  description: string | null
  image_url: string | null
}

export interface AssetsResult {
  characters: CharacterAsset[]
  scenes: SceneAsset[]
  props: PropAsset[]
}

export function addProp(episodeId: number, name: string, description: string) {
  return request.post('/assets/props', { episode_id: episodeId, name, description })
}

export function getAssets(dramaId: number): Promise<AssetsResult> {
  return request.get<unknown, AssetsResult>('/assets', {
    params: { drama_id: dramaId },
  })
}
