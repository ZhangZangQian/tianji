import { Component, type ErrorInfo, type ReactNode } from 'react'

type Props = { children: ReactNode }
type State = { failed: boolean }

export class AppErrorBoundary extends Component<Props, State> {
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
          <h1>Workbench unavailable</h1>
          <p>Refresh the page to start a new session.</p>
        </main>
      )
    }
    return this.props.children
  }
}
