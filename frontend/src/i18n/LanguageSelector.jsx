import { MenuItem, Select } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { displayText } from './text.js';

export default function LanguageSelector() {
  const { i18n } = useTranslation();
  return <Select size="small" value={i18n.language}
    onChange={event => { void i18n.changeLanguage(event.target.value); }}
    inputProps={{ 'aria-label': displayText('Interface language') }}
    sx={{ minWidth: 76, flexShrink: 0, typography: 'body2' }}>
    <MenuItem sx={{ typography: 'body2' }} value="en" lang="en">EN</MenuItem>
    <MenuItem sx={{ typography: 'body2' }} value="uk" lang="uk">UK</MenuItem>
  </Select>;
}
