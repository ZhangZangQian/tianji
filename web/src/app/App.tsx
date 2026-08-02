import { RouterProvider } from 'react-router'

import { AppProviders } from './providers'
import { workbenchRouter } from './router'

export function App() {
  return (
    <AppProviders>
      <RouterProvider router={workbenchRouter} />
    </AppProviders>
  )
}
