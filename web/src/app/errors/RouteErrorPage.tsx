import { Button, Result } from 'antd'
import { useTranslation } from 'react-i18next'
import { isRouteErrorResponse, useRouteError } from 'react-router'

export function RouteErrorPage() {
  const { t } = useTranslation()
  const error = useRouteError()
  let status: '403' | '404' | '500' = '500'
  let title = t('errors.routeUnavailable')
  let detail = 'The route could not be loaded. Try returning to the workspace.'
  if (isRouteErrorResponse(error)) {
    if (error.status === 403) {
      status = '403'
      title = t('errors.accessDenied')
    } else if (error.status === 404) {
      status = '404'
      title = t('errors.pageNotFound')
    } else if (error.status === 503) {
      title = t('errors.serviceUnavailable')
    }
    if (typeof error.data === 'string') detail = error.data
  }
  return (
    <Result
      status={status}
      title={title}
      subTitle={detail}
      extra={<Button href="/workspace">{t('common.returnToWorkspace')}</Button>}
    />
  )
}
