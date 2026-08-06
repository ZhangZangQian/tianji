import { createElement } from 'react'
import {
  createBrowserRouter,
  createMemoryRouter,
  Navigate,
  type RouteObject,
} from 'react-router'

import { RouteErrorPage } from './errors/RouteErrorPage'
import { AppShell } from './layout/AppShell'

const routes: RouteObject[] = [
  {
    path: '/',
    element: createElement(AppShell),
    hydrateFallbackElement: createElement(AppShell),
    errorElement: createElement(RouteErrorPage),
    children: [
      { index: true, element: createElement(Navigate, { to: '/workspace', replace: true }) },
      {
        path: 'workspace',
        lazy: async () => ({ Component: (await import('@/pages/workspace/WorkspacePage')).WorkspacePage }),
      },
      {
        path: 'sessions',
        lazy: async () => ({ Component: (await import('@/pages/sessions/SessionsPage')).SessionsPage }),
      },
      {
        path: 'operations',
        lazy: async () => ({ Component: (await import('@/pages/operations/OperationsPage')).OperationsPage }),
      },
      {
        path: 'approvals',
        lazy: async () => ({ Component: (await import('@/pages/approvals/ApprovalsPage')).ApprovalsPage }),
      },
      {
        path: 'incidents',
        lazy: async () => ({ Component: (await import('@/pages/incidents/IncidentsPage')).IncidentsPage }),
      },
      {
        path: 'admin',
        lazy: async () => ({ Component: (await import('@/pages/admin/AdminPage')).AdminPage }),
      },
    ],
  },
]

export function createWorkbenchRouter(initialEntries?: string[]) {
  return initialEntries
    ? createMemoryRouter(routes, { initialEntries })
    : createBrowserRouter(routes)
}

export const workbenchRouter = createWorkbenchRouter()
