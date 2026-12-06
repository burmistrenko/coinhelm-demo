import { cloneElement, forwardRef, useId } from 'react';
import { FormControlLabel } from '@mui/material';

// Keep an accessible name without HTML label's synthetic input click.
// Only the control's own input changes state; its caption/container do not.
const ControlLabel = forwardRef(function ControlLabel({ control, label, sx, ...props }, ref) {
  const labelId = useId();
  const inputSlot = control.props.slotProps?.input;
  const accessibleInput = (ownerState) => ({
    ...(typeof inputSlot === 'function' ? inputSlot(ownerState) : inputSlot),
    'aria-labelledby': labelId,
  });
  const namedControl = cloneElement(control, {
    slotProps: { ...control.props.slotProps, input: accessibleInput },
  });
  return <FormControlLabel {...props} ref={ref} as="div"
    sx={[...(Array.isArray(sx) ? sx : sx ? [sx] : []), { cursor: 'default', '& .MuiFormControlLabel-label': { cursor: 'default' } }]}
    control={namedControl} label={<span id={labelId}>{label}</span>} />;
});

export default ControlLabel;
