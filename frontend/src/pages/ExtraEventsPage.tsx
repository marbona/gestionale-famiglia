import { useEffect, useState, type FormEvent } from 'react';
import axios from 'axios';
import { format, parseISO } from 'date-fns';
import {
  Alert, Box, Button, Chip, Container, Dialog, DialogActions, DialogContent,
  DialogTitle, LinearProgress, MenuItem, Paper, Stack, Table, TableBody,
  TableCell, TableContainer, TableHead, TableRow, TextField, Typography,
} from '@mui/material';

const api = '/api/extra-events';
const payers = { COMUNE: 'Conto comune', ANNA: 'Anna', MARCO: 'Marco' } as const;
type Payer = keyof typeof payers;
const payerKeys = Object.keys(payers) as Payer[];
const euros = new Intl.NumberFormat('it-IT', { style: 'currency', currency: 'EUR' });
const money = (cents: number) => euros.format(cents / 100);
const cents = (value: string) => Math.round(Number(value) * 100);
const budgetCents = (value: string) => {
  const amount = value.trim().replace(',', '.');
  if (!/^\d+(?:\.\d{1,2})?$/.test(amount) || cents(amount) > 2147483647) {
    throw new Error('Inserisci un budget valido con al massimo due decimali.');
  }
  return cents(amount);
};

interface EventSummary {
  id: number;
  name: string;
  budget_cents: number;
  archived: boolean;
}

interface Expense {
  id: number;
  date: string;
  description: string;
  amount_cents: number;
  payer: Payer;
}

interface EventDetail extends EventSummary {
  expenses: Expense[];
}

type Editor =
  | { kind: 'event'; name: string; budget: string; id?: number }
  | { kind: 'budget'; budget: string }
  | { kind: 'expense'; date: string; description: string; amount: string; payer: Payer; id?: number };
type Removal = { kind: 'event' } | { kind: 'expense'; expense: Expense };

function errorMessage(error: unknown) {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    if (typeof detail === 'string') return detail;
    if (error.response?.status === 422) return 'Controlla i dati inseriti.';
  } else if (error instanceof Error) {
    return error.message;
  }
  return 'Operazione non riuscita. Riprova.';
}

export default function ExtraEventsPage() {
  const [events, setEvents] = useState<EventSummary[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [event, setEvent] = useState<EventDetail | null>(null);
  const [loadingList, setLoadingList] = useState(true);
  const [loadingEvent, setLoadingEvent] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [dialogError, setDialogError] = useState<string | null>(null);
  const [editor, setEditor] = useState<Editor | null>(null);
  const [removal, setRemoval] = useState<Removal | null>(null);
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    axios.get<EventSummary[]>(api + '/', { signal: controller.signal }).then(({ data }) => {
      setEvents(data);
      setSelected(current => data.some(item => item.id === current) ? current : data[0]?.id ?? null);
    }).catch(error => {
      if (!axios.isCancel(error)) setError(errorMessage(error));
    }).finally(() => {
      if (!controller.signal.aborted) setLoadingList(false);
    });
    return () => controller.abort();
  }, [refresh]);

  useEffect(() => {
    setEvent(null);
    if (selected === null) {
      setLoadingEvent(false);
      return;
    }
    const controller = new AbortController();
    setLoadingEvent(true);
    axios.get<EventDetail>(api + '/' + selected, { signal: controller.signal }).then(({ data }) => {
      setEvent(data);
    }).catch(error => {
      if (!axios.isCancel(error)) setError(errorMessage(error));
    }).finally(() => {
      if (!controller.signal.aborted) setLoadingEvent(false);
    });
    return () => controller.abort();
  }, [selected, refresh]);

  const selectEvent = (id: number) => {
    setError(null);
    setSelected(id);
  };

  const openEditor = (next: Editor) => {
    setDialogError(null);
    setEditor(next);
  };

  const confirmRemoval = (next: Removal) => {
    setDialogError(null);
    setRemoval(next);
  };

  const mutate = async (action: () => Promise<unknown>) => {
    setSaving(true);
    setError(null);
    setDialogError(null);
    try {
      await action();
      setEditor(null);
      setRemoval(null);
      setRefresh(value => value + 1);
    } catch (error) {
      if (editor || removal) setDialogError(errorMessage(error));
      else setError(errorMessage(error));
    } finally {
      setSaving(false);
    }
  };

  const url = api + '/' + selected;
  const saveEditor = (submit: FormEvent<HTMLFormElement>) => {
    submit.preventDefault();
    if (!editor || saving) return;
    void mutate(async () => {
      if (editor.kind === 'event') {
        if (!editor.name.trim()) throw new Error('Inserisci il nome dell’evento.');
        const data = { name: editor.name.trim(), budget_cents: budgetCents(editor.budget) };
        if (editor.id !== undefined) {
          await axios.put(url, data);
        } else {
          const { data: created } = await axios.post<EventSummary>(api + '/', data);
          setEvents(items => [created, ...items]);
          setSelected(created.id);
        }
      } else if (editor.kind === 'budget') {
        await axios.put(url + '/budget', { budget_cents: budgetCents(editor.budget) });
      } else {
        if (!editor.description.trim()) throw new Error('Inserisci la descrizione della spesa.');
        const data = { date: editor.date, description: editor.description.trim(), amount_cents: cents(editor.amount), payer: editor.payer };
        if (editor.id !== undefined) await axios.put(url + '/expenses/' + editor.id, data);
        else await axios.post(url + '/expenses', data);
      }
    });
  };

  const totals = { COMUNE: 0, ANNA: 0, MARCO: 0 };
  for (const expense of event?.expenses ?? []) totals[expense.payer] += expense.amount_cents;
  const spent = totals.COMUNE + totals.ANNA + totals.MARCO;
  const remaining = (event?.budget_cents ?? 0) - spent;
  const current = event?.id === selected ? event : null;
  const selectedSummary = events.find(item => item.id === selected);

  return (
    <Container maxWidth="lg" sx={{ py: 3 }}>
      <Typography variant="h4" component="h1" sx={{ mb: 2 }}>Eventi Extra</Typography>
      {error && <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError(null)}>{error}</Alert>}
      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: '230px minmax(0, 1fr)' }, gap: 3 }}>
        <Stack component="aside" spacing={2}>
          {[false, true].map(archived => {
            const options = events.filter(item => item.archived === archived);
            return (
              <TextField key={String(archived)} select fullWidth size="small"
                label={archived ? 'Eventi archiviati' : 'Eventi attivi'}
                value={selectedSummary?.archived === archived ? selected : ''}
                onChange={change => selectEvent(Number(change.target.value))}
                disabled={loadingList || saving || !options.length}>
                <MenuItem value="" disabled>{options.length ? 'Seleziona un evento' : 'Nessun evento'}</MenuItem>
                {options.map(item => <MenuItem key={item.id} value={item.id}>{item.name}</MenuItem>)}
              </TextField>
            );
          })}
        </Stack>
        <Stack spacing={2}>
          <Button variant="contained" sx={{ alignSelf: 'center' }} disabled={saving || loadingList}
            onClick={() => openEditor({ kind: 'event', name: '', budget: '' })}>Nuovo evento extra</Button>
          {(loadingList || loadingEvent) && <LinearProgress />}
          {current && (
            <>
              <Paper variant="outlined" sx={{ p: 2 }}>
                <Stack direction="row" sx={{ flexWrap: 'wrap', alignItems: 'center', gap: 1, mb: 2 }}>
                  <Typography variant="h5" component="h2" sx={{ flexGrow: 1, overflowWrap: 'anywhere' }}>{current.name}</Typography>
                  {current.archived ? (
                    <>
                      <Chip label="Archiviato" size="small" />
                      <Button disabled={saving} onClick={() => void mutate(() => axios.put(url + '/status', { archived: false }))}>Riattiva</Button>
                      <Button color="error" disabled={saving} onClick={() => confirmRemoval({ kind: 'event' })}>Elimina evento</Button>
                    </>
                  ) : (
                    <>
                      <Button disabled={saving} onClick={() => openEditor({ kind: 'event', id: current.id, name: current.name, budget: (current.budget_cents / 100).toFixed(2) })}>Modifica evento</Button>
                      <Button disabled={saving} onClick={() => void mutate(() => axios.put(url + '/status', { archived: true }))}>Archivia</Button>
                    </>
                  )}
                </Stack>
                <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(120px, 1fr))', gap: 2 }}>
                  {[
                    { label: 'Budget', amount: current.budget_cents, action: !current.archived && (
                      <Button size="small" variant="outlined" disabled={saving} sx={{ mt: 0.5 }}
                        onClick={() => openEditor({ kind: 'budget', budget: (current.budget_cents / 100).toFixed(2).replace('.', ',') })}>
                        Modifica budget
                      </Button>
                    ) },
                    { label: 'Speso', amount: spent },
                    { label: 'Residuo', amount: remaining, overBudget: remaining < 0 },
                    ...payerKeys.map(key => ({ label: payers[key], amount: totals[key], overBudget: false })),
                  ].map(({ label, amount, overBudget, action }) => (
                    <Box key={label}>
                      <Typography variant="body2" color="text.secondary">{label}</Typography>
                      <Typography variant="h6" color={overBudget ? 'error' : 'text.primary'}>{money(amount)}</Typography>
                      {action}
                    </Box>
                  ))}
                </Box>
              </Paper>
              <Paper variant="outlined">
                <Stack direction="row" sx={{ p: 2, alignItems: 'center', justifyContent: 'space-between', gap: 1 }}>
                  <Typography variant="h6" component="h3">Spese</Typography>
                  {!current.archived && <Button variant="contained" disabled={saving}
                    onClick={() => openEditor({ kind: 'expense', date: format(new Date(), 'yyyy-MM-dd'), description: '', amount: '', payer: 'COMUNE' })}>Aggiungi spesa</Button>}
                </Stack>
                {current.expenses.length ? (
                  <TableContainer>
                    <Table size="small" aria-label="Spese dell’evento">
                      <TableHead><TableRow>
                        <TableCell>Data</TableCell><TableCell>Descrizione</TableCell><TableCell>Pagato da</TableCell>
                        <TableCell align="right">Importo</TableCell>
                        {!current.archived && <TableCell align="right">Azioni</TableCell>}
                      </TableRow></TableHead>
                      <TableBody>
                        {current.expenses.map(expense => (
                          <TableRow key={expense.id}>
                            <TableCell sx={{ whiteSpace: 'nowrap' }}>{format(parseISO(expense.date), 'dd/MM/yyyy')}</TableCell>
                            <TableCell sx={{ overflowWrap: 'anywhere', minWidth: 110 }}>{expense.description}</TableCell>
                            <TableCell>{payers[expense.payer]}</TableCell>
                            <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>{money(expense.amount_cents)}</TableCell>
                            {!current.archived && <TableCell align="right">
                              <Button size="small" disabled={saving} onClick={() => openEditor({
                                kind: 'expense', id: expense.id, date: expense.date, description: expense.description,
                                amount: (expense.amount_cents / 100).toFixed(2), payer: expense.payer,
                              })}>Modifica</Button>
                              <Button size="small" color="error" disabled={saving} onClick={() => confirmRemoval({ kind: 'expense', expense })}>Elimina</Button>
                            </TableCell>}
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </TableContainer>
                ) : <Typography color="text.secondary" sx={{ px: 2, pb: 2 }}>Nessuna spesa registrata.</Typography>}
              </Paper>
            </>
          )}
          {!loadingList && !events.length && !error && <Typography align="center" color="text.secondary">Nessun evento extra.</Typography>}
        </Stack>
      </Box>
      {editor && (
        <Dialog open onClose={() => { if (!saving) setEditor(null); }} fullWidth maxWidth="xs">
          <Box component="form" onSubmit={saveEditor}>
            <DialogTitle>{editor.kind === 'budget' ? 'Modifica budget' : editor.kind === 'event' ? (editor.id ? 'Modifica evento' : 'Nuovo evento extra') : (editor.id ? 'Modifica spesa' : 'Aggiungi spesa')}</DialogTitle>
            <DialogContent>
              <Stack spacing={2} sx={{ pt: 1 }}>
                {dialogError && <Alert severity="error">{dialogError}</Alert>}
                {editor.kind !== 'expense' ? (
                  <>
                    {editor.kind === 'event' && (
                      <TextField autoFocus required label="Nome evento" value={editor.name} disabled={saving}
                        slotProps={{ htmlInput: { maxLength: 150 } }}
                        onChange={change => setEditor({ ...editor, name: change.target.value })} />
                    )}
                    <TextField autoFocus={editor.kind === 'budget'} required label="Budget (€)" value={editor.budget}
                      disabled={saving} slotProps={{ htmlInput: { inputMode: 'decimal' } }}
                      onChange={change => setEditor({ ...editor, budget: change.target.value })} />
                  </>
                ) : (
                  <>
                    <TextField autoFocus required label="Descrizione" value={editor.description} disabled={saving}
                      slotProps={{ htmlInput: { maxLength: 250 } }}
                      onChange={change => setEditor({ ...editor, description: change.target.value })} />
                    <TextField required label="Data" type="date" value={editor.date} disabled={saving}
                      slotProps={{ inputLabel: { shrink: true } }}
                      onChange={change => setEditor({ ...editor, date: change.target.value })} />
                    <TextField required label="Importo (€)" type="number" value={editor.amount} disabled={saving}
                      slotProps={{ htmlInput: { min: 0.01, max: 21474836.47, step: 0.01 } }}
                      onChange={change => setEditor({ ...editor, amount: change.target.value })} />
                    <TextField select label="Pagato da" value={editor.payer} disabled={saving}
                      onChange={change => setEditor({ ...editor, payer: change.target.value as Payer })}>
                      {payerKeys.map(key => <MenuItem key={key} value={key}>{payers[key]}</MenuItem>)}
                    </TextField>
                  </>
                )}
              </Stack>
            </DialogContent>
            <DialogActions>
              <Button disabled={saving} onClick={() => setEditor(null)}>Annulla</Button>
              <Button type="submit" variant="contained" disabled={saving}>Salva</Button>
            </DialogActions>
          </Box>
        </Dialog>
      )}
      {removal && (
        <Dialog open onClose={() => { if (!saving) setRemoval(null); }} fullWidth maxWidth="xs">
          <DialogTitle>{removal.kind === 'event' ? 'Eliminare l’evento?' : 'Eliminare la spesa?'}</DialogTitle>
          <DialogContent>
            {dialogError && <Alert severity="error" sx={{ mb: 2 }}>{dialogError}</Alert>}
            <Typography>{removal.kind === 'event' ? `«${current?.name}» e tutte le relative spese saranno eliminati definitivamente.` : `«${removal.expense.description}» sarà eliminata definitivamente.`}</Typography>
          </DialogContent>
          <DialogActions>
            <Button autoFocus disabled={saving} onClick={() => setRemoval(null)}>Annulla</Button>
            <Button color="error" variant="contained" disabled={saving}
              onClick={() => void mutate(async () => {
                if (removal.kind === 'event') {
                  await axios.delete(url);
                  const remainingEvents = events.filter(item => item.id !== selected);
                  setEvents(remainingEvents);
                  setSelected(remainingEvents[0]?.id ?? null);
                } else {
                  await axios.delete(url + '/expenses/' + removal.expense.id);
                }
              })}>Elimina</Button>
          </DialogActions>
        </Dialog>
      )}
    </Container>
  );
}
