import { EventNotice } from '../../../components/FloatingNotice';
import { useEffect, useMemo, useState } from 'react';
import { Accordion, AccordionSummary, AccordionDetails, Alert, Autocomplete, Box, Button, CircularProgress, Stack, TextField, Typography, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, ToggleButton, ToggleButtonGroup } from '@mui/material';
import ExpandMoreOutlinedIcon from '@mui/icons-material/ExpandMoreOutlined';
import { useAccount } from '../../../app/AccountContext';
import { createAccountApi } from '../../../api/client';

const defaults=['ADAUSDT','AVAXUSDT','AINUSDT','LINKUSDT'];
const number=(value,digits=1)=>value==null?'—':new Intl.NumberFormat('en-US',{maximumFractionDigits:digits}).format(Number(value));
const percent=(value)=>value==null?'—':`${number(Number(value)*100,2)}%`;
function Workspace({account}) {
  const api=useMemo(()=>createAccountApi(account.id),[account.id]);
  const [symbols,setSymbols]=useState(defaults);
  const [steps,setSteps]=useState('0.20, 0.30, 0.50, 0.75, 1.00');
  const [item,setItem]=useState(null); const [history,setHistory]=useState([]);
  const [error,setError]=useState(''); const [starting,setStarting]=useState(false); const [stepFilter,setStepFilter]=useState('all');
  const pending=starting||['QUEUED','RUNNING'].includes(item?.status);
  const parsed=[...new Set(steps.split(',').map(s=>s.trim()).filter(Boolean))];
  const valid=parsed.length>0&&parsed.length<=10&&parsed.every(s=>Number.isFinite(Number(s))&&Number(s)>0);
  useEffect(()=>{let active=true;api.getGridOpportunityHistory().then(r=>{if(active)setHistory(r.items||[]);}).catch(e=>{if(active)setError(e.message);});return()=>{active=false;};},[api,item?.status]);
  useEffect(()=>{
    if(!['QUEUED','RUNNING'].includes(item?.status))return;
    let active=true;
    const poll=()=>api.getGridOpportunities(item.id).then(r=>{if(active)setItem(r.item);}).catch(e=>{if(active)setError(e.message);});
    const timer=setInterval(poll,3000);poll();return()=>{active=false;clearInterval(timer);};
  },[api,item?.id,item?.status]);
  const run=async(repeat=false)=>{setStarting(true);setError('');try{const r=await api.startGridOpportunities(repeat?{symbols:item.inputs.symbols,stepsPercent:item.inputs.stepsPercent,endTime:item.inputs.endTime}:{symbols,stepsPercent:parsed});setItem(r.item);}catch(e){setError(e.message);}finally{setStarting(false);}};
  const result=item?.result;
  return <Stack spacing={2}>
    <Typography variant="body2" color="text.secondary">Opportunity analysis using 30 days of closed minute candles · {account.exchange}. When loading for the first time, the calculation may take several minutes.</Typography>
    <Stack direction={{xs:'column',md:'row'}} spacing={2}>
      <Autocomplete multiple freeSolo options={defaults} value={symbols} disabled={pending} onChange={(_,values)=>setSymbols([...new Set(values.map(s=>s.trim().toUpperCase()))].slice(0,4))} renderInput={params=><TextField {...params} size="small" label="Coins · up to 4"/>} sx={{flex:1,minWidth:220}}/>
      <TextField size="small" label="Steps, % separated by commas" value={steps} disabled={pending} onChange={e=>setSteps(e.target.value)} sx={{minWidth:280}}/>
      <Button variant="contained" disabled={pending||!valid||!symbols.length} onClick={()=>run()} startIcon={pending?<CircularProgress size={16}/>:null}>Calculate</Button>
    </Stack>
    {error?<EventNotice severity="error">{error}</EventNotice>:null}
    {item?.status==='ERROR'?<Alert severity="warning">{item.error}</Alert>:null}
    {pending?<Typography variant="body2">{({WAITING_BUDGET:'Paused by Binance request budget',RATE_LIMIT_PAUSE:'Paused by Binance rate limit',DOWNLOADING:'Loading candles',CALCULATING:'Calculating opportunities',CACHE_CHECK:'Checking the cache',SYMBOL_COMPLETE:'Calculation complete for this coin',VALIDATING:'Checking trading instruments'})[item?.progress?.stage]||'Calculation in queue'} · {item?.progress?.symbol||''}{item?.progress?.requests?` · requests: ${item.progress.requests}`:''}{item?.progress?.waitSeconds?` · wait ${item.progress.waitSeconds} s`:''}</Typography>:null}
    {result?<>
      <Alert severity="info">{result.disclaimer}</Alert>
      <Stack direction={{xs:'column',sm:'row'}} spacing={2} alignItems="center" justifyContent="space-between">
        <Typography variant="body2">{new Date(result.startTime).toLocaleString('en-US')} — {new Date(result.endTime).toLocaleString('en-US')} · end not included</Typography>
        <Button variant="outlined" disabled={pending} onClick={()=>run(true)}>Repeat the same period · check cache</Button>
      </Stack>
      {result.symbols.map(row=><Typography variant="caption" key={row.symbol}>{row.symbol}: {row.coverage.candles}/{row.coverage.expectedCandles} candles · from cache {row.coverage.cacheHits} · loaded {row.coverage.downloadedCandles} · candle requests {row.coverage.requests}</Typography>)}
      <ToggleButtonGroup exclusive size="small" value={stepFilter} onChange={(_,v)=>v&&setStepFilter(v)} sx={{flexWrap:'wrap'}}><ToggleButton value="all">All steps</ToggleButton>{item.inputs.stepsPercent.map(step=><ToggleButton key={step} value={step}>{number(step,2)}%</ToggleButton>)}</ToggleButtonGroup>
      <Typography variant="caption" color="text.secondary">Average, minimum and maximum - over five grid offsets. The 7/30 day rates are normalized by the duration of the analysis. The completion fraction is the sum of cycles / the sum of entries. Sensitivity = (max − min) / average.</Typography>
      <TableContainer><Table size="small" aria-label="Grid Opportunities"><TableHead><TableRow>{['Coin','Step, %','Average frequency / 30d','Min. cycles','Max. cycles','Sensitivity','Completion rate','Open · average','Level crossings · average'].map(label=><TableCell key={label}>{label}</TableCell>)}</TableRow></TableHead><TableBody>
      {result.symbols.flatMap(row=>row.steps.filter(s=>stepFilter==='all'||s.stepPercent===stepFilter).map(step=><TableRow key={`${row.symbol}-${step.stepPercent}`}><TableCell><Box fontWeight={800}>{row.symbol.replace(/USDT$/,'')}</Box></TableCell><TableCell>{number(step.stepPercent,2)}</TableCell><TableCell>{number(step.aggregates.normalizedCycles30d.average)}</TableCell><TableCell>{number(step.aggregates.completedCycles.min,0)}</TableCell><TableCell>{number(step.aggregates.completedCycles.max,0)}</TableCell><TableCell>{percent(step.offsetSensitivity)}</TableCell><TableCell>{percent(step.completionRate)}</TableCell><TableCell>{number(step.aggregates.openOpportunitiesAtEnd.average)}</TableCell><TableCell>{number(step.aggregates.rawCrossings.average)}</TableCell></TableRow>))}
      </TableBody></Table></TableContainer>
      <Box component="details"><Box component="summary" sx={{cursor:'pointer'}}>Metrics for each offset</Box><TableContainer sx={{maxHeight:420}}><Table size="small" stickyHeader><TableHead><TableRow>{['Coin','Step, %','Offset','Up','Down','Entries','Cycles','Open','Completed / level crossings','Cycles/day','Frequency / 7d','Frequency / 30d'].map(x=><TableCell key={x}>{x}</TableCell>)}</TableRow></TableHead><TableBody>{result.symbols.flatMap(coin=>coin.steps.filter(s=>stepFilter==='all'||s.stepPercent===stepFilter).flatMap(step=>step.offsets.map(row=><TableRow key={`${coin.symbol}-${step.stepPercent}-${row.offset}`}><TableCell>{coin.symbol.replace(/USDT$/,'')}</TableCell><TableCell>{number(step.stepPercent,2)}</TableCell><TableCell>{number(row.offset)}</TableCell>{['upCrossings','downCrossings','eligibleEntries','completedCycles','openOpportunitiesAtEnd'].map(key=><TableCell key={key}>{number(row[key],0)}</TableCell>)}<TableCell>{percent(row.completedPerRawCrossing)}</TableCell><TableCell>{number(row.cyclesPerDay,2)}</TableCell><TableCell>{number(row.normalizedCycles7d)}</TableCell><TableCell>{number(row.normalizedCycles30d)}</TableCell></TableRow>)))}</TableBody></Table></TableContainer></Box>
    </>:null}
    <Box><Typography fontWeight={800} sx={{mb:1}}>History of Grid Opportunities</Typography><Stack spacing={1}>{history.map(row=><Stack key={row.id} direction="row" spacing={2} alignItems="center"><Typography variant="body2" sx={{flex:1}}>{new Date(row.createdAt).toLocaleString('en-US')} · {row.inputs.symbols.join(', ')} · {({COMPLETE:'Ready',ERROR:'Error',RUNNING:'Calculation',QUEUED:'Queued'})[row.status]}</Typography><Button size="small" onClick={()=>{setItem(row);setStepFilter('all');}}>Open</Button></Stack>)}</Stack></Box>
  </Stack>;
}
export default function GridOpportunitiesPanel(){
 const {account}=useAccount();const [expanded,setExpanded]=useState(false);
 return <Accordion expanded={expanded} onChange={(_,value)=>setExpanded(value)} disableGutters elevation={0} sx={{border:'1px solid',borderColor:'divider',borderRadius:1,'&:before':{display:'none'}}}>
  <AccordionSummary expandIcon={<ExpandMoreOutlinedIcon/>}><Typography variant="h6" fontWeight={900}>Grid Opportunities</Typography></AccordionSummary>
  {expanded?<AccordionDetails>{account?.exchange==='BINANCE'?<Workspace key={account.id} account={account}/>:<Alert severity="info">Select your Binance Futures account.</Alert>}</AccordionDetails>:null}
 </Accordion>;
}
