import { EventNotice } from '../components/FloatingNotice';
import LanguageSelector from '../i18n/LanguageSelector';
import { useState } from 'react';
import { Alert, Box, Button, Card, CardContent, Stack, TextField, Typography } from '@mui/material';
import SailingOutlinedIcon from '@mui/icons-material/SailingOutlined';

export default function LoginPage({ onLogin, demo = { enabled: false } }) {
  const [email, setEmail] = useState(demo.enabled ? demo.guestEmail : '');
  const [password, setPassword] = useState(demo.enabled ? demo.guestPassword : '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const signIn = async (address, secret) => {
    setBusy(true);
    setError('');
    try {
      await onLogin(address, secret);
    } catch (requestError) {
      setError(requestError.message || 'Sign-in failed');
    } finally {
      setBusy(false);
    }
  };
  const submit = (event) => {
    event.preventDefault();
    void signIn(email, password);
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
          {demo.enabled ? <Alert severity="info" sx={{ mb: 2 }}>
            Demo access: the credentials are pre-filled. The demo is read-only.
          </Alert> : null}
          <Box component="form" onSubmit={submit}>
            <Stack spacing={2}>
              <TextField label="Email" value={email} onChange={(event) => setEmail(event.target.value)} autoComplete="email" required />
              <TextField label="Password" type="password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="current-password" required />
              {error ? <EventNotice severity="error">{error}</EventNotice> : null}
              <Button type="submit" variant="contained" size="large" disabled={busy}>
                {busy ? 'Signing in…' : 'Sign in'}
              </Button>
              {demo.enabled ? <Button variant="outlined" size="large" disabled={busy}
                onClick={() => void signIn(demo.guestEmail, demo.guestPassword)}>Continue as guest</Button> : null}
            </Stack>
          </Box>
        </CardContent>
      </Card>
    </Box>
  );
}
