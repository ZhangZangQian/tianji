export const semanticTokens = {
  color: {
    primary: '#155EEF',
    primaryHover: '#004EEB',
    surface: '#FFFFFF',
    surfaceMuted: '#F5F7FA',
    canvas: '#EEF2F7',
    border: '#D8DEE9',
    text: '#172B4D',
    textMuted: '#5E6C84',
    success: '#168F48',
    warning: '#B25E09',
    error: '#C9372C',
    info: '#155EEF',
  },
  radius: {
    control: 8,
    panel: 12,
  },
  layout: {
    navigationWidth: 224,
    navigationCollapsedWidth: 80,
    contextRailWidth: 320,
  },
} as const

export const operationalStatusColors = {
  queued: semanticTokens.color.info,
  running: semanticTokens.color.primary,
  waitingApproval: semanticTokens.color.warning,
  succeeded: semanticTokens.color.success,
  failed: semanticTokens.color.error,
  cancelled: semanticTokens.color.textMuted,
} as const
