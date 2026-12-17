import request from './request'

export interface ScriptVersion {
  id: number
  label: string
  created_at: string
}

export function listScriptVersions(episodeId: number, page: number) {
  return request.get<unknown, { items: ScriptVersion[]; total: number }>(
    `/episodes/${episodeId}/script-versions`,
    { params: { page } },
  )
}

export function getScriptVersion(episodeId: number, id: number) {
  return request.get<unknown, { id: number; script_content: string }>(
    `/episodes/${episodeId}/script-versions/${id}`,
  )
}
