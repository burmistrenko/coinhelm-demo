export const restorationPending = (status) => ['CANCELLING', 'MARGIN_SUBMITTING', 'MARGIN_ACCEPTED', 'RESTORING', 'UNCERTAIN', 'CHECKING'].includes(status);

export function restorationConfig(form) {
  const result = { ...form, buyCells: Number(form.buyCells), sellCells: Number(form.sellCells) };
  for (const key of ['quantity', 'stepPct', 'maxCapitalUsdt']) {
    if (String(form[key] ?? '').trim() === '' || !Number.isFinite(Number(form[key])) || Number(form[key]) <= 0) {
      throw new Error('Specify the positive volume, step and limit of additional capital.');
    }
  }
  if (Number(form.stepPct) >= 100 || !Number.isFinite(Number(form.minimumNet)) || Number(form.minimumNet) < 0 || String(form.minimumNet).trim() === '') throw new Error('Check the step and minimum NET.');
  if (['buyCells', 'sellCells'].some(k => !Number.isInteger(result[k]) || result[k] < 1 || result[k] > 40)) throw new Error('The number of BUY and SELL must be from 1 to 40.');
  if (form.centerPrice !== '' && (!Number.isFinite(Number(form.centerPrice)) || Number(form.centerPrice) <= 0)) throw new Error('Enter a positive center price, or leave blank for a market-based calculation.');
  return result;
}

export const restorationStatusLabel = (status) => ({ QUOTED: 'Calculation is ready', CANCELLING: 'Canceling and reconciling pairs', REQUOTE: 'Recalculate after cancellation', MARGIN_SUBMITTING: 'Submitting margin top-up', MARGIN_ACCEPTED: 'Confirming margin', RESTORING: 'Placing and reconciling the grid', UNCERTAIN: 'The result requires verification', CHECKING: 'Checking status', DONE: 'The grid has been restored', ABORTED: 'Grid restoration aborted' }[status] || status);
