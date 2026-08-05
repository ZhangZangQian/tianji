export type ExecutorConnection = {
  cluster_id: string
  executor_id: string | null
  connected: boolean
  connected_at: string | null
  last_heartbeat_at: string | null
}
