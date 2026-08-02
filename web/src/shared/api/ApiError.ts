export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail: string,
    readonly requestId: string | null = null,
  ) {
    super(detail)
    this.name = 'ApiError'
  }
}
