import { useState } from 'react';
import { Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, Stack, Tooltip, Typography } from '@mui/material';
import InfoOutlinedIcon from '@mui/icons-material/InfoOutlined';

// One layout for ordinary and neutral working Grid cards.
export default function GridFactColumns({ symbol, groups, renderExtraActions, renderInfo, onInfo }) {
  const [info, setInfo] = useState(null);
  const details = info ? renderInfo?.(info.title) : null;
  return <>
    <Box sx={{ minWidth: 0, containerType: 'inline-size', mt: 1.5 }}><Box aria-label={`Grid information ${symbol}`} tabIndex={0} sx={{
      display: 'grid', gridAutoFlow: 'column', gridAutoColumns: { xs: 'minmax(260px,85%)', sm: '280px' },
      overflowX: 'auto', scrollSnapType: 'x proximity', gap: 1.25, pb: 1,
      scrollbarWidth: 'thin', scrollbarColor: theme => `${theme.palette.divider} transparent`,
      '@container (min-width: 1400px)': { gridTemplateColumns: 'repeat(5,minmax(0,1fr))', gridAutoFlow: 'row', gridAutoColumns: 'auto', overflowX: 'visible', pb: 0 },
    }}>
      {groups.map(([title, facts, note]) => <Box key={title} sx={{ minWidth: 0, scrollSnapAlign: 'start', px: 1.5, py: 1.25, border: '1px solid', borderColor: 'divider', borderRadius: 1.5, bgcolor: 'action.hover' }}>
        <Stack direction="row" alignItems="center" justifyContent="space-between" spacing={.5}>
          <Typography variant="overline" color="text.secondary" fontWeight={900}>{title}</Typography>
          <Stack direction="row" alignItems="center" spacing={.25}>
            {renderExtraActions?.(title)}
            {note ? <Tooltip title={`Details: ${title}`} arrow><IconButton size="small" aria-label={`Information: ${title}`} onClick={onInfo?.[title] || (() => setInfo({ title, note }))}><InfoOutlinedIcon fontSize="small" /></IconButton></Tooltip> : null}
          </Stack>
        </Stack>
        <Stack spacing={1.1} sx={{ mt: .5 }}>
          {facts.map(([label, value, color]) => <Box key={label}><Typography variant="caption" color="text.secondary" display="block">{label}</Typography><Typography fontWeight={900} color={color} sx={{ overflowWrap: 'anywhere' }}>{value}</Typography></Box>)}
        </Stack>
      </Box>)}
    </Box></Box>
    <Dialog open={Boolean(info)} onClose={() => setInfo(null)} fullWidth maxWidth={details ? "md" : "sm"}>
      <DialogTitle>{info?.title} · {symbol}</DialogTitle>
      <DialogContent dividers>
        {details}
        <Typography variant="body2" sx={{ whiteSpace: 'pre-line', mt: details ? 2 : 0 }}>{info?.note}</Typography>
      </DialogContent>
      <DialogActions><Button onClick={() => setInfo(null)}>Close</Button></DialogActions>
    </Dialog>
  </>;
}
