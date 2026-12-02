import { ApiError, apiFetch, authHeaders, detailFromPayload, notifyUnauthorized } from './client'

export type KbFile = {
  id: number
  kb_id: number
  filename: string
  status: string
  chunk_count: number
  error_msg: string | null
  create_time: string
}

export function listFiles(name: string): Promise<KbFile[]> {
  return apiFetch<KbFile[]>(`/api/v1/kb/${encodeURIComponent(name)}/files`)
}

export function deleteFile(name: string, fileId: number): Promise<{ ok: boolean }> {
  return apiFetch<{ ok: boolean }>(
    `/api/v1/kb/${encodeURIComponent(name)}/files/${fileId}`,
    { method: 'DELETE' },
  )
}

export function reingestFile(
  name: string,
  fileId: number,
  body?: { chunk_size?: number; chunk_overlap?: number },
): Promise<KbFile> {
  return apiFetch<KbFile>(
    `/api/v1/kb/${encodeURIComponent(name)}/files/${fileId}/reingest`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body ?? {}),
    },
  )
}

/** XHR 上传（fetch 拿不到上传字节进度）；错误经同一 detail 归一化抛 ApiError。 */
export function uploadFile(
  name: string,
  file: File,
  onProgress?: (percent: number) => void,
): Promise<KbFile> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `/api/v1/kb/${encodeURIComponent(name)}/files`)
    // M7：XHR 不走 apiFetch，鉴权头必须手动附（终审 Critical#1——漏带则开令牌后上传恒 401）
    for (const [k, v] of Object.entries(authHeaders())) xhr.setRequestHeader(k, v)
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) {
        onProgress(Math.round((e.loaded / e.total) * 100))
      }
    }
    xhr.onload = () => {
      let payload: unknown = null
      try {
        payload = JSON.parse(xhr.responseText)
      } catch {
        /* 空体 */
      }
      if (xhr.status >= 200 && xhr.status < 300) resolve(payload as KbFile)
      else {
        if (xhr.status === 401) notifyUnauthorized() // 与 fetch 路径一致：触发 AuthGate 弹窗
        reject(new ApiError(xhr.status, detailFromPayload(payload, `HTTP ${xhr.status}`)))
      }
    }
    xhr.onerror = () => reject(new ApiError(0, '网络错误'))
    const fd = new FormData()
    fd.append('file', file)
    xhr.send(fd)
  })
}
