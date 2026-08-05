import i18n, { currentLocale } from '@/shared/i18n'
import { apiPath } from '@/shared/config/runtime-config'

import { ApiError } from './ApiError'

type ApiRequestOptions = Omit<RequestInit, 'body' | 'headers'> & {
  token?: string | null
  headers?: HeadersInit
  body?: BodyInit | null
  json?: unknown
}

type ErrorPayload = {
  detail?: unknown
}

export async function apiRequest<T = void>(
  path: string,
  options: ApiRequestOptions = {},
): Promise<T> {
  const { token, headers: initialHeaders, json, body, ...requestOptions } = options
  const headers = new Headers(initialHeaders)
  if (token) headers.set('Authorization', `Bearer ${token}`)
  headers.set('Accept-Language', currentLocale())
  let requestBody = body
  if (json !== undefined) {
    headers.set('Content-Type', 'application/json')
    requestBody = JSON.stringify(json)
  }

  const response = await fetch(apiPath(path), {
    ...requestOptions,
    headers,
    body: requestBody,
  })
  if (!response.ok) {
    throw await toApiError(response)
  }
  if (response.status === 204) return undefined as T
  const contentType = response.headers.get('Content-Type') ?? ''
  if (!contentType.includes('application/json')) return undefined as T
  return (await response.json()) as T
}

async function toApiError(response: Response): Promise<ApiError> {
  let detail = response.statusText || i18n.t('common.requestFailed')
  const contentType = response.headers.get('Content-Type') ?? ''
  if (contentType.includes('application/json')) {
    try {
      const payload = (await response.json()) as ErrorPayload
      if (typeof payload.detail === 'string' && payload.detail.trim()) {
        detail = payload.detail
      }
    } catch {
      detail = response.statusText || i18n.t('common.requestFailed')
    }
  }
  return new ApiError(response.status, detail, response.headers.get('X-Request-ID'))
}
