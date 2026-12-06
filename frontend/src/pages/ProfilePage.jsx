import { useState } from 'react';
import {
  Button, Card, CardContent, Grid, Stack, TextField, Typography,
} from '@mui/material';
import { api } from '../api/client';
import FloatingNotice from '../components/FloatingNotice';

export default function ProfilePage({ user }) {
  const [passwords, setPasswords] = useState({ currentPassword: '', newPassword: '', confirmPassword: '' });
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  const changePassword = async () => {
    setBusy(true);
    setNotice(null);
    try {
      await api.changePassword(passwords);
      setPasswords({ currentPassword: '', newPassword: '', confirmPassword: '' });
      setNotice({ severity: 'success', text: 'Password has been changed. Previously issued tokens are no longer valid.' });
    } catch (error) {
      setNotice({ severity: 'error', text: error.message });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Stack spacing={2}>
      <Typography variant="h5" fontWeight={900}>Profile</Typography>
      <FloatingNotice notice={notice} onClose={() => setNotice(null)} />
      <Card><CardContent>
        <Typography variant="h6" fontWeight={900} sx={{ mb: 2 }}>Current user</Typography>
        <Grid container spacing={2}>
          <Grid size={{ xs: 12, md: 8 }}><TextField fullWidth label="Login" value={user.email} slotProps={{ input: { readOnly: true } }} /></Grid>
          <Grid size={{ xs: 12, md: 4 }}><TextField fullWidth label="Role" value={user.role === 'admin' ? 'Administrator' : 'User'} slotProps={{ input: { readOnly: true } }} /></Grid>
        </Grid>
      </CardContent></Card>
      <Card><CardContent>
        <Typography variant="h6" fontWeight={900}>Change password</Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mt: .5, mb: 2 }}>Minimum 10 characters, upper and lowercase letters, numbers and special characters.</Typography>
        <Grid container spacing={2}>
          {[
            ['currentPassword', 'Current Password'],
            ['newPassword', 'New Password'],
            ['confirmPassword', 'Repeat new password'],
          ].map(([key, label]) => <Grid key={key} size={{ xs: 12, md: 4 }}><TextField fullWidth type="password" label={label} value={passwords[key]} onChange={(event) => setPasswords((current) => ({ ...current, [key]: event.target.value }))} /></Grid>)}
        </Grid>
        <Button variant="contained" disabled={busy} onClick={changePassword} sx={{ mt: 2 }}>{busy ? 'Saving…' : 'Change password'}</Button>
      </CardContent></Card>
    </Stack>
  );
}
