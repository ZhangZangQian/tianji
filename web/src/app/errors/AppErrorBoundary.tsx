import { Component, type ErrorInfo, type ReactNode } from 'react'
import { withTranslation, type WithTranslation } from 'react-i18next'

type Props = { children: ReactNode } & WithTranslation
type State = { failed: boolean }

class AppErrorBoundaryBase extends Component<Props, State> {
  state: State = { failed: false }

  static getDerivedStateFromError(): State {
    return { failed: true }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    void error
    void info
    // Production telemetry may be connected here without exposing error details in the UI.
  }

  render() {
    if (this.state.failed) {
      return (
        <main>
          <h1>{this.props.t('errors.workbenchUnavailable')}</h1>
          <p>{this.props.t('errors.refreshToRestart')}</p>
        </main>
      )
    }
    return this.props.children
  }
}

export const AppErrorBoundary = withTranslation()(AppErrorBoundaryBase)
