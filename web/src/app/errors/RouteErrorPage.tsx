import { Button, Result } from 'antd'
import { isRouteErrorResponse, useRouteError } from 'react-router'

export function RouteErrorPage() {
  const error = useRouteError()
  let status: '403' | '404' | '500' = '500'
  let title = 'Workbench route unavailable'
  let detail = 'The route could not be loaded. Try returning to the workspace.'
  if (isRouteErrorResponse(error)) {
    if (error.status === 403) {
      status = '403'
      title = 'Access denied'
    } else if (error.status === 404) {
      status = '404'
      title = 'Page not found'
    } else if (error.status === 503) {
      title = 'Service unavailable'
    }
    if (typeof error.data === 'string') detail = error.data
  }
  return (
    <Result
      status={status}
      title={title}
      subTitle={detail}
      extra={<Button href="/workspace">Return to workspace</Button>}
    />
  )
}
