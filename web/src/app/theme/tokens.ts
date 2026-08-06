/**
 * Semantic colour tokens for the Tianji workbench (light theme).
 *
 * Naming follows the prototype's "mission log" concept: neutral graphite
 * surfaces, a teal agent accent (`signal`), an amber human gate (`guard`),
 * and status colours that are the only chroma on the page.
 *
 * Every custom component reads its colours from `--tianji-*` CSS variables
 * (injected from here in `app/theme/theme.ts`), so the hex values below are
 * the single source of truth for both Ant Design tokens and custom CSS.
 */
export const semanticTokens = {
  color: {
    /** neutral graphite ink + surface scale */
    text: '#20262E',
    textMuted: '#4B5563',
    textFaint: '#8892A0',
    surface: '#FCFDFE',
    surfaceMuted: '#F1F4F8',
    canvas: '#EEF1F5',
    border: '#DDE3EA',
    borderStrong: '#C2CCD6',
    /** agent accent — teal */
    primary: '#0E7490',
    primaryHover: '#0A5B72',
    primarySurface: '#E3F1F5',
    /** human gate — amber */
    warning: '#C2410C',
    warningHover: '#9A3412',
    warningSurface: '#FDEEE2',
    /** status */
    success: '#15803D',
    successSurface: '#E3F1E9',
    error: '#C0392B',
    errorSurface: '#FBEAE7',
    info: '#0E7490',
    /** text on solid fills */
    onInk: '#FFFFFF',
    onPrimary: '#FFFFFF',
    onWarning: '#FFFFFF',
    onSuccess: '#FFFFFF',
    onError: '#FFFFFF',
    /** special surfaces */
    userBubble: '#20262E',
    userBubbleText: '#F2F5F9',
    commandBackground: '#101419',
    commandText: '#DBE4EE',
    commandDim: '#687380',
    /** sider chrome */
    siderBackground: '#FFFFFF',
    siderText: '#4A5562',
    siderTextStrong: '#20262E',
    siderTextMuted: '#8A94A1',
    siderHover: '#F1F4F8',
    siderActive: '#E9EEF4',
    siderActiveBorder: '#D5DDE6',
    siderLine: '#E6EBF1',
  },
  radius: {
    control: 6,
    panel: 10,
  },
  layout: {
    navigationWidth: 224,
    navigationCollapsedWidth: 80,
    contextRailWidth: 300,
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
