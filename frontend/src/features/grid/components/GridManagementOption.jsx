import { Box, Button, Typography } from '@mui/material';
import { alpha } from '@mui/material/styles';

// The same layout and theme accents for every management action.
export default function GridManagementOption({ title, text, icon: Icon, color = 'primary', disabled, onClick }) {
  // Scheduling and partial reduction have dedicated accents so themes whose
  // primary/secondary match warning/success still distinguish these actions.
  const accent = theme => ({ primary: '#7aa2f7', secondary: '#bb9af7' }[color] || theme.palette[color].main);
  return <Button variant="outlined" color={color} disabled={disabled} onClick={onClick}
    sx={theme => ({
      color: accent(theme), width: '100%', justifyContent: 'flex-start', textAlign: 'left', gap: 1.5,
      px: 1.5, py: 1.25, textTransform: 'none',
      borderColor: alpha(accent(theme), .55),
      backgroundColor: alpha(accent(theme), .08),
      '&:hover': { borderColor: accent(theme), backgroundColor: alpha(accent(theme), .16) },
      '&.Mui-disabled': { color: theme.palette.action.disabled, borderColor: theme.palette.action.disabledBackground, backgroundColor: 'transparent' },
    })}>
    <Icon sx={{ flexShrink: 0 }} />
    <Box><Typography component="span" display="block" fontWeight={800}>{title}</Typography>
      <Typography component="span" display="block" variant="body2" color={disabled ? 'inherit' : 'text.secondary'}>{text}</Typography></Box>
  </Button>;
}
