import { EventNotice } from '../components/FloatingNotice';
import LanguageSelector from '../i18n/LanguageSelector';
import { useState } from 'react';
import { Alert, Box, Button, Card, CardContent, Stack, TextField, Typography } from '@mui/material';
import SailingOutlinedIcon from '@mui/icons-material/SailingOutlined';

export default function LoginPage({ onLogin }) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const submit = async (event) => {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      await onLogin(email, password);
    } catch (requestError) {
      setError(requestError.message || 'Sign-in failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Box sx={{ minHeight: '100vh', display: 'grid', placeItems: 'center', p: 2 }}>
      <Card sx={{ width: '100%', maxWidth: 440, backgroundColor: 'rgba(7,20,37,.88)' }}>
        <CardContent sx={{ p: { xs: 3, sm: 4 }, '&:last-child': { pb: { xs: 3, sm: 4 } } }}>
          <Box sx={{ display: 'flex', justifyContent: 'flex-end', mb: 2 }}><LanguageSelector /></Box>
          <Stack direction="row" spacing={1.25} alignItems="center">
            <SailingOutlinedIcon color="primary" sx={{ fontSize: 38 }} />
            <Typography variant="h3" sx={{ fontWeight: 900, letterSpacing: '-0.05em' }}>CoinHelm</Typography>
          </Stack>
          <Typography color="text.secondary" sx={{ mt: 1, mb: 3 }}>
            Your keys. Your trades. Your helm.
          </Typography>
          <Box component="form" onSubmit={submit}>
            <Stack spacing={2}>
              <TextField label="Email" value={email} onChange={(event) => setEmail(event.target.value)} autoComplete="email" required />
              <TextField label="Password" type="password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="current-password" required />
              {error ? <EventNotice severity="error">{error}</EventNotice> : null}
              <Button type="submit" variant="contained" size="large" disabled={busy}>
                {busy ? 'Signing in…' : 'Sign in'}
              </Button>
            </Stack>
          </Box>
        </CardContent>
      </Card>
    </Box>
  );
}
