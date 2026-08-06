/**
 * Tianji Modern design tokens — single source of truth for both antd
 * ConfigProvider (via theme.ts) and CSS custom properties (via theme.ts
 * applyWorkbenchCssVars). Never hard-code hex/px/font-family in components.
 *
 * Spec: docs/superpowers/specs/2026-08-06-tianji-modern-ui-design.md
 */

export const colorTokens = {
  gray: {
    1: '#FCFCFD',
    2: '#F9FAFB',
    3: '#F3F4F6',
    4: '#E5E7EB',
    5: '#D1D5DB',
    6: '#9CA3AF',
    7: '#6B7280',
    8: '#4B5563',
    9: '#1F2937',
    10: '#111827',
    11: '#030712',
    12: '#000000',
  },
  accent: {
    1: '#EEF0FF',
    2: '#E0E3FF',
    3: '#C7CCFF',
    9: '#5E6AD2',
    10: '#4F56C4',
    11: '#3F46A8',
  },
  success: '#10B981',
  successBg: '#ECFDF5',
  warning: '#F59E0B',
  warningBg: '#FFFBEB',
  error: '#EF4444',
  errorBg: '#FEF2F2',
  info: '#3B82F6',
  infoBg: '#EFF6FF',
  userBubble: '#111827',
  userBubbleText: '#FCFCFD',
  codeBg: '#111827',
  codeText: '#E5E7EB',
} as const

export const typographyTokens = {
  fontSans:
    "'Inter', -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Noto Sans SC', 'Microsoft YaHei', sans-serif",
  fontMono:
    "'JetBrains Mono', ui-monospace, 'SF Mono', 'Cascadia Mono', Menlo, Consolas, monospace",
  textXs: 12,
  textSm: 13,
  textBase: 14,
  textMd: 16,
  textLg: 18,
  textXl: 20,
  text2xl: 24,
  text3xl: 30,
  text4xl: 36,
  lineHeightTight: 1.3,
  lineHeightBase: 1.5,
  letterSpacingNormal: 0,
  weightRegular: 400,
  weightMedium: 500,
  weightSemibold: 600,
} as const

export const spacingTokens = {
  space1: 4,
  space2: 8,
  space3: 12,
  space4: 16,
  space5: 20,
  space6: 24,
  space8: 32,
  space10: 40,
  space12: 48,
  space16: 64,
  space20: 80,
} as const

export const radiusTokens = {
  sm: 4,
  md: 6,
  lg: 8,
  xl: 12,
  full: 9999,
} as const

export const shadowTokens = {
  rest: '0 1px 2px 0 rgb(0 0 0 / 0.04)',
  raised: '0 2px 4px -1px rgb(0 0 0 / 0.06), 0 4px 8px -2px rgb(0 0 0 / 0.05)',
  overlay: '0 4px 12px -2px rgb(0 0 0 / 0.08), 0 12px 32px -8px rgb(0 0 0 / 0.12)',
} as const

export const layoutTokens = {
  navWidth: 240,
  navCollapsedWidth: 64,
  topbarHeight: 64,
  contentMaxWidth: 1200,
  contentPadding: 32,
  contextRailWidth: 280,
  readableTextMaxWidth: 480,
  viewportHeight: '100vh',
  edgeOffset: 0,
  borderWidth: 1,
  borderStyleSolid: 'solid',
  topbarZIndex: 30,
  fullHeight: '100%',
  zero: 0,
  displayFlex: 'flex',
  displayGrid: 'grid',
  flexDirectionColumn: 'column',
  flexDirectionRowReverse: 'row-reverse',
  flexWrap: 'wrap',
  alignStart: 'flex-start',
  alignCenter: 'center',
  alignBaseline: 'baseline',
  justifyCenter: 'center',
  justifyBetween: 'space-between',
  textAlignCenter: 'center',
  flexGrow: 1,
  flexShrink: 0,
  fullWidth: '100%',
  displayInlineBlock: 'inline-block',
  cursorPointer: 'pointer',
  transparent: 'transparent',
  metadataLabelWidth: 120,
  gridAutoFill: '1fr',
  wordBreak: 'break-word',
} as const

/** Reusable dimensions for compact text-entry controls. */
export const controlTokens = {
  height: 32,
  inputMinWidth: 260,
  inputMaxWidth: 420,
  inputPaddingBlock: 4,
  inputPaddingInline: 12,
} as const

/** Component-level measurements for compact inline status labels. */
export const statusBadgeTokens = {
  display: 'inline-flex',
  gap: spacingTokens.space1,
  paddingBlock: spacingTokens.space1,
  paddingInline: spacingTokens.space2,
  lineHeight: 18,
  whiteSpace: 'nowrap',
} as const

/** Status → semantic color mapping for Run/Incident/Approval badges. */
export const operationalStatusColors = {
  queued: colorTokens.info,
  running: colorTokens.accent[9],
  waitingApproval: colorTokens.warning,
  succeeded: colorTokens.success,
  failed: colorTokens.error,
  cancelled: colorTokens.gray[7],
} as const

/**
 * @deprecated Backward-compatible alias kept while consumers migrate.
 * New code must import colorTokens/typographyTokens/... directly.
 * Removed in Task 5.2.
 */
export const semanticTokens = {
  color: {
    text: colorTokens.gray[9],
    textMuted: colorTokens.gray[8],
    textFaint: colorTokens.gray[7],
    surface: colorTokens.gray[2],
    surfaceMuted: colorTokens.gray[3],
    canvas: colorTokens.gray[1],
    border: colorTokens.gray[4],
    borderStrong: colorTokens.gray[5],
    primary: colorTokens.accent[9],
    primaryHover: colorTokens.accent[10],
    primarySurface: colorTokens.accent[1],
    warning: colorTokens.warning,
    warningHover: '#D97706',
    warningSurface: colorTokens.warningBg,
    success: colorTokens.success,
    successSurface: colorTokens.successBg,
    error: colorTokens.error,
    errorSurface: colorTokens.errorBg,
    info: colorTokens.info,
    onInk: '#FFFFFF',
    onPrimary: '#FFFFFF',
    onWarning: '#FFFFFF',
    onSuccess: '#FFFFFF',
    onError: '#FFFFFF',
    userBubble: colorTokens.userBubble,
    userBubbleText: colorTokens.userBubbleText,
    commandBackground: colorTokens.codeBg,
    commandText: colorTokens.codeText,
    commandDim: colorTokens.gray[6],
    siderBackground: colorTokens.gray[2],
    siderText: colorTokens.gray[8],
    siderTextStrong: colorTokens.gray[10],
    siderTextMuted: colorTokens.gray[7],
    siderHover: colorTokens.gray[3],
    siderActive: colorTokens.accent[1],
    siderActiveBorder: colorTokens.accent[3],
    siderLine: colorTokens.gray[4],
  },
  radius: { control: radiusTokens.md, panel: radiusTokens.lg },
  layout: {
    navigationWidth: 224,
    navigationCollapsedWidth: 80,
    contextRailWidth: layoutTokens.contextRailWidth,
  },
} as const
