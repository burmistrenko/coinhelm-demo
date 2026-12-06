import { useCallback, useEffect, useState } from 'react';
import {
  Button, Card, CardContent, Dialog, DialogActions, DialogContent, DialogTitle, Pagination, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, TextField, Typography,
} from '@mui/material';
import PersonAddOutlinedIcon from '@mui/icons-material/PersonAddOutlined';
import { api } from '../api/client';
import FloatingNotice from '../components/FloatingNotice';

function generatePassword() {
  const bytes = new Uint32Array(18);
  window.crypto.getRandomValues(bytes);
  const alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789!@#$%';
  return `${'Aa1!'}${Array.from(bytes, (value) => alphabet[value % alphabet.length]).join('')}`;
}

export default function AdminPage() {
  const [data, setData] = useState({ items: [], pagination: { page: 1, pages: 1, total: 0 } });
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ email: '', password: '' });
  const [notice, setNotice] = useState(null);

  const load = useCallback(async () => {
    try { setData(await api.getUsers({ search, page })); }
    catch (error) { setNotice({ severity: 'error', text: error.message }); }
  }, [page, search]);
  useEffect(() => { load(); }, [load]);

  const startCreate = () => {
    setForm({ email: '', password: generatePassword() });
    setOpen(true);
  };
  const create = async () => {
    try {
      await api.createUser(form);
      setOpen(false);
      setNotice({ severity: 'success', text: `User ${form.email} has been created. Save the given password in a secure manner.` });
      await load();
    } catch (error) { setNotice({ severity: 'error', text: error.message }); }
  };

  return <Stack spacing={2}>
    <Stack direction={{ xs: 'column', sm: 'row' }} justifyContent="space-between" spacing={2}>
      <div><Typography variant="h5" fontWeight={900}>Users</Typography><Typography variant="body2" color="text.secondary">Only list and creation of new users.</Typography></div>
      <Button variant="contained" startIcon={<PersonAddOutlinedIcon />} onClick={startCreate}>New user</Button>
    </Stack>
    <FloatingNotice notice={notice} onClose={() => setNotice(null)} />
    <Card><CardContent><TextField size="small" label="Search by email" value={search} onChange={(event) => { setSearch(event.target.value); setPage(1); }} /></CardContent></Card>
    <TableContainer component={Card}><Table><TableHead><TableRow><TableCell>User</TableCell><TableCell>Creation date</TableCell></TableRow></TableHead><TableBody>
      {data.items.map((user) => <TableRow key={user.id}><TableCell sx={{ fontWeight: 700 }}>{user.email}</TableCell><TableCell>{new Date(user.createdAt).toLocaleString('en-US')}</TableCell></TableRow>)}
      {!data.items.length ? <TableRow><TableCell colSpan={2} align="center" sx={{ py: 5, color: 'text.secondary' }}>No users found</TableCell></TableRow> : null}
    </TableBody></Table></TableContainer>
    <Pagination page={data.pagination.page} count={data.pagination.pages} onChange={(_, value) => setPage(value)} color="primary" />
    <Dialog open={open} onClose={() => setOpen(false)} fullWidth maxWidth="sm">
      <DialogTitle>New user</DialogTitle><DialogContent><Stack spacing={2} sx={{ mt: 1 }}>
        <TextField label="Email" value={form.email} onChange={(event) => setForm((current) => ({ ...current, email: event.target.value }))} />
        <TextField label="Password" value={form.password} onChange={(event) => setForm((current) => ({ ...current, password: event.target.value }))} helperText="The password is shown to the administrator only in this form." />
        <Button variant="outlined" onClick={() => setForm((current) => ({ ...current, password: generatePassword() }))}>Generate another password</Button>
      </Stack></DialogContent><DialogActions><Button onClick={() => setOpen(false)}>Cancel</Button><Button variant="contained" onClick={create} disabled={!form.email || !form.password}>Create</Button></DialogActions>
    </Dialog>
  </Stack>;
}
