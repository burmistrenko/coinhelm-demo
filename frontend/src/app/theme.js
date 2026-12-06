import { alpha, createTheme } from '@mui/material/styles';

const common = {
  typography: {
    fontFamily: 'Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
    button: { textTransform: 'none', fontWeight: 700 },
    h4: { fontWeight: 850, letterSpacing: '-0.035em' },
    h5: { fontWeight: 800, letterSpacing: '-0.025em' },
  },
  shape: { borderRadius: 14 },
};

export function buildTheme(name, locale) {
  const girl = name === 'crypto-girl';
  const luxury = name === 'quiet-luxury';
  const custom = {
    'tokyo-night': {
      // Adapted from the Tokyo Night palette; semantic accents share its pastel saturation.
      primary: '#bb9af7', secondary: '#7aa2f7', background: '#11131d', paper: '#1c2030',
      elevated: '#252b3e', text: '#f4f6ff', muted: '#c8cfe3', border: '#7aa2f7',
      success: '#73daca', error: '#f7768e', warning: '#ff9e64', info: '#7dcfff',
    },
    'quiet-luxury': {
      primary: '#f2c65a', secondary: '#24d6a0', background: '#101012', paper: '#242426',
      elevated: '#303034', text: '#ffffff', muted: '#dedee3', border: '#b7b7c2',
      success: '#24d6a0', error: '#ff6278', warning: '#f2c65a', info: '#a7c7d2',
    },
  }[name];
  const primary = custom?.primary || (girl ? '#ff1493' : '#7dd3fc');
  const secondary = custom?.secondary || (girl ? '#86eef5' : '#a5b4fc');
  const background = custom?.background || (girl ? '#090b12' : '#080f1d');
  const paper = custom?.paper || (girl ? '#151a26' : '#111e31');
  const elevated = custom?.elevated || (girl ? '#202838' : '#192b42');
  const text = custom?.text || (girl ? '#fff8fc' : '#f1f7ff');
  const muted = custom?.muted || (girl ? '#bcc7da' : '#b4c5db');
  const border = alpha(custom?.border || (girl ? '#a9cae4' : '#9ebedf'), luxury ? 0.35 : 0.19);
  return createTheme({
    ...common,
    ...(luxury ? { typography: {
      ...common.typography,
      body2: { fontSize: '0.9375rem' },
      caption: { fontSize: '0.8125rem' },
    } } : {}),
    palette: {
      mode: 'dark',
      primary: { main: primary, contrastText: girl ? '#260015' : '#081828' },
      secondary: { main: secondary, contrastText: background },
      background: { default: background, paper },
      text: { primary: text, secondary: muted },
      success: { main: custom?.success || (girl ? '#56e5cf' : '#63d9a3'), contrastText: '#07251a' },
      error: { main: custom?.error || (girl ? '#d7a4ff' : '#ff716c'), contrastText: girl ? '#211037' : '#2b0808' },
      warning: { main: custom?.warning || (girl ? '#fff09a' : '#ffc46b'), contrastText: '#332609' },
      info: { main: custom?.info || (girl ? '#86eef5' : '#82cfff'), contrastText: '#071e30' },
      divider: border,
      action: { hover: alpha(primary, 0.07), selected: alpha(primary, 0.13), focus: alpha(primary, 0.18) },
    },
    components: {
      MuiCssBaseline: {
        styleOverrides: {
          body: {
            minHeight: '100vh',
            background: luxury ? background : custom ? `radial-gradient(ellipse at 0% 0%, ${alpha(secondary, .07)}, transparent 50%), ${background}` : girl
              ? 'radial-gradient(ellipse at 0% 0%, rgba(141,218,255,.045), transparent 48%), #090b12'
              : 'radial-gradient(ellipse at 0% 0%, rgba(85,151,213,.12), transparent 48%), radial-gradient(ellipse at 100% 100%, rgba(88,105,178,.08), transparent 50%), #080f1d',
          },
        },
      },
      MuiCard: {
        styleOverrides: {
          root: {
            backgroundImage: 'none',
            border: `1px solid ${border}`,
            boxShadow: `0 8px 28px ${alpha(background, 0.22)}`,
          },
        },
      },
      MuiCardContent: {
        styleOverrides: { root: { '&:last-child': { paddingBottom: 16 } } },
      },
      MuiPaper: { styleOverrides: { root: { backgroundImage: 'none' } } },
      ...(name === 'tokyo-night' ? {
        MuiAlert: {
          styleOverrides: {
            root: { borderRadius: 14, '& .MuiAlert-icon': { color: 'inherit' } },
            ...Object.fromEntries(['Success', 'Error', 'Warning', 'Info'].flatMap((severity) => {
              const color = custom[severity.toLowerCase()];
              return [
                [`standard${severity}`, { backgroundColor: alpha(color, .09), color, border: `1px solid ${alpha(color, .35)}` }],
                [`filled${severity}`, { backgroundColor: color, color: background, border: `1px solid ${alpha(color, .6)}` }],
              ];
            })),
          },
        },
      } : {}),
      ...(girl ? {
        MuiAlert: {
          styleOverrides: {
            root: { borderRadius: 14, '& .MuiAlert-icon': { color: 'inherit' } },
            filledWarning: { backgroundColor: '#fff2ae', color: '#332609', border: '1px solid #fff7d3' },
            filledSuccess: { backgroundColor: '#baf8ed', color: '#073b35', border: '1px solid #dcfff7' },
            filledInfo: { backgroundColor: '#b5f3fa', color: '#0b3544', border: '1px solid #d9fbff' },
            filledError: { backgroundColor: '#e5caff', color: '#361451', border: '1px solid #f3e5ff' },
            standardWarning: { backgroundColor: '#29271c', color: '#fff2ae', border: '1px solid #726742' },
            standardSuccess: { backgroundColor: '#152b2b', color: '#9cf3e1', border: '1px solid #35645e' },
            standardInfo: { backgroundColor: '#172b35', color: '#b5f3fa', border: '1px solid #3c626e' },
            standardError: { backgroundColor: '#2a203a', color: '#e5caff', border: '1px solid #695181' },
          },
        },
        MuiChip: { styleOverrides: { colorSecondary: { backgroundColor: '#ffcae5', color: '#45112f' }, outlinedSecondary: { backgroundColor: alpha('#ffcae5', .06), color: '#ffcae5', borderColor: alpha('#ffcae5', .5) } } },
      } : {}),
      MuiDialog: { styleOverrides: { paper: { backgroundColor: elevated, border: `1px solid ${border}`, boxShadow: '0 24px 80px rgba(0,0,0,.5)' } } },
      MuiMenu: { styleOverrides: {
        // Open menus are interactive and must sit above NotificationProvider (tooltip + 1).
        root: ({ theme }) => ({ zIndex: theme.zIndex.tooltip + 2 }),
        paper: { backgroundColor: elevated, border: `1px solid ${border}` },
      } },
      MuiAutocomplete: { styleOverrides: { paper: { backgroundColor: elevated, border: `1px solid ${border}` } } },
      MuiTableCell: { styleOverrides: { head: { backgroundColor: custom ? background : girl ? '#0e1320' : '#0c1727', color: muted, fontWeight: 700 }, root: { borderColor: border } } },
      MuiTableRow: { styleOverrides: { root: { '&:hover > td': { backgroundColor: alpha(primary, 0.035) } } } },
      MuiOutlinedInput: { styleOverrides: { root: {
        backgroundColor: luxury ? '#151517' : alpha(background, 0.3),
        '& .MuiOutlinedInput-notchedOutline': { borderColor: alpha(muted, luxury ? 0.5 : 0.3) },
        '&:hover .MuiOutlinedInput-notchedOutline': { borderColor: alpha(muted, 0.65) },
        ...(luxury ? { '& input::placeholder': { color: muted, opacity: 0.85 } } : {}),
      } } },
      ...(luxury ? {
        MuiInputLabel: { styleOverrides: { root: { color: muted, fontWeight: 500 } } },
        MuiFormHelperText: { styleOverrides: { root: { color: muted } } },
        MuiChip: { styleOverrides: { root: { fontWeight: 500 }, filledDefault: { backgroundColor: '#38383d', color: '#ffffff' } } },
      } : {}),
      MuiButton: {
        defaultProps: { disableElevation: true },
        styleOverrides: {
          root: { borderRadius: 10 },
          textPrimary: { color: girl ? '#ff74bc' : primary },
          outlinedPrimary: { color: girl ? '#ff74bc' : primary, borderColor: alpha(primary, 0.55), '&:hover': { borderColor: primary, backgroundColor: alpha(primary, 0.09) } },
          containedPrimary: { '&:hover': { backgroundColor: custom ? primary : girl ? '#df087b' : '#a2e0ff' } },
        },
      },
      MuiTab: { styleOverrides: { root: { borderRadius: '8px 8px 0 0', '&.Mui-selected': { color: girl ? '#ff74bc' : primary, backgroundColor: alpha(primary, 0.07) } } } },
      MuiFormLabel: { styleOverrides: { root: { '&.Mui-focused': { color: girl ? '#ff74bc' : primary } } } },
      MuiToggleButton: { styleOverrides: { root: { color: muted, borderColor: border, '&.Mui-selected': { color: text, backgroundColor: alpha(primary, 0.18), borderColor: alpha(primary, 0.5), '&:hover': { backgroundColor: alpha(primary, 0.24) } } } } },
    },
  }, locale || {});
}
