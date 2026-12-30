/** How well the partner's own fields are read, and the samples that teach them. */
import { useCallback, useEffect, useState } from 'react';
import { GraduationCap, Upload } from 'lucide-react';

import {
  addTrainingSample, deleteTrainingSample, forceTraining, listTrainings, listTrainingSamples, type Training, type TrainingSample,
} from '../api/partnerSetup';
import type { FieldDef } from '../api/fields';
import { useRunner } from '../lib/useRunner';
import NoticeLine from './NoticeLine';

const STATUS: Record<Training['status'], string> = { PENDING: 'Pending', TRAINING: 'In training', ACTIVE: 'Active', NEEDS_SAMPLES: 'Needs samples' };
const words = (v: TrainingSample['found']) => (Array.isArray(v) ? v.map((x) => x || '—').join(', ') : v) || 'nothing';
const cell = { padding: '6px 8px', verticalAlign: 'top' as const };

function Samples({ training, detail, run }: { training: Training; detail: boolean; run: ReturnType<typeof useRunner>['run'] }) {
  const [samples, setSamples] = useState<TrainingSample[]>([]);
  const [file, setFile] = useState<File | null>(null);
  const [expected, setExpected] = useState('');
  const [round, setRound] = useState(0);
  useEffect(() => { listTrainingSamples(training.id).then(setSamples).catch(() => setSamples([])); }, [training]);

  return (
    <div style={{ padding: '8px 0 16px' }}>
      <form style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'flex-end' }} onSubmit={async (e) => {
        e.preventDefault();
        const values = detail ? expected.split('\n').map((v) => v.trim()) : [expected.trim()];
        if (file && await run(() => addTrainingSample(training.id, file, values), 'Sample added.')) {
          setFile(null);
          setExpected('');
          setRound(round + 1);
        }
      }}>
        <label>Sample document<input key={round} className="field-input" type="file" required accept="application/pdf,image/*" onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></label>
        <label style={{ flex: '1 1 220px' }}>{detail ? 'The right value of each row, one on each line' : 'The right value, as printed'}
          {detail ? <textarea className="field-input" rows={3} required value={expected} onChange={(e) => setExpected(e.target.value)} />
            : <input className="field-input" required value={expected} onChange={(e) => setExpected(e.target.value)} />}</label>
        <button className="btn-primary" type="submit"><Upload size={16} /> Add sample</button>
        <button className="btn-secondary" type="button" onClick={() => run(() => forceTraining(training.id, !training.forced),
          training.forced ? 'The field waits for its training again.' : 'The field is returned from now on. Check its values: they are marked as unsure.')}>
          {training.forced ? 'Wait for training' : 'Return it now anyway'}</button>
      </form>
      {samples.length > 0 && <table style={{ borderCollapse: 'collapse', fontSize: 13, marginTop: 10, width: '100%' }}>
        <thead><tr className="text-muted" style={{ textAlign: 'left' }}><th style={cell}>Sample</th><th style={cell}>Right value</th><th style={cell}>MediScan read</th><th style={cell}>Printed as</th><th /></tr></thead>
        <tbody>{samples.map((s) => (
          <tr key={s.id} style={{ borderTop: '1px solid var(--border-glass)' }}>
            <td style={{ ...cell, overflowWrap: 'anywhere' }}>{s.file_name ?? `Confirmed scan ${s.scan_id}`}</td><td style={cell}>{words(s.expected)}</td>
            <td style={{ ...cell, color: s.correct ? 'var(--success)' : s.correct === false ? 'var(--danger)' : undefined }}>
              {s.waiting ? 'Being read…' : s.error ?? (s.correct ? 'The same' : words(s.found))}</td>
            <td style={cell}>{s.label ?? '—'}</td>
            <td style={{ ...cell, textAlign: 'right' }}><button className="btn-secondary" onClick={() => run(() => deleteTrainingSample(training.id, s.id), 'Sample removed.')}>Remove</button></td>
          </tr>
        ))}</tbody>
      </table>}
    </div>
  );
}

export default function FieldTraining({ fields }: { fields: FieldDef[] }) {
  const [trainings, setTrainings] = useState<Training[]>([]);
  const [open, setOpen] = useState<number | null>(null);
  const load = useCallback(async () => setTrainings(await listTrainings()), []);
  const { notice, run } = useRunner(load);
  useEffect(() => { load().catch(() => setTrainings([])); }, [load, fields]);
  const reading = trainings.some((t) => t.waiting > 0);
  useEffect(() => {
    if (!reading) return undefined;
    const timer = setInterval(() => { load().catch(() => undefined); }, 5000);
    return () => clearInterval(timer);
  }, [reading, load]);

  if (trainings.length === 0) return null;
  const named = new Map(fields.map((f) => [f.code, f]));
  return (
    <div className="glass-card" style={{ marginBottom: 16 }}>
      <h3 style={{ display: 'flex', alignItems: 'center', gap: 8 }}><GraduationCap size={18} /> Training of your fields</h3>
      <p className="text-muted" style={{ marginTop: -8 }}>
        A new field is returned once MediScan reads it right on {trainings[0].target}% of at least {trainings[0].enough} samples. Scans your
        users confirm count as samples; add 5 to 10 documents here to get there sooner.
      </p>
      <NoticeLine notice={notice} />
      <div style={{ overflowX: 'auto' }}>
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 14 }}>
          <thead><tr className="text-muted" style={{ textAlign: 'left', fontSize: 12 }}><th style={cell}>Field</th><th style={cell}>Document</th><th style={cell}>Status</th><th style={cell}>Samples</th><th style={cell}>Accuracy</th><th /></tr></thead>
          {trainings.map((t) => (
            <tbody key={t.id}>
              <tr style={{ borderTop: '1px solid var(--border-glass)' }}>
                <td style={cell}>{named.get(t.field_code)?.name ?? t.field_code}</td><td style={cell}>{t.business_type} › {t.document}</td>
                <td style={cell}>{STATUS[t.status]}{t.forced && t.status !== 'ACTIVE' ? ', returned anyway' : ''}{t.message && <div className="text-muted" style={{ fontSize: 12 }}>{t.message}</div>}</td>
                <td style={cell}>{t.samples}{t.waiting > 0 && ` + ${t.waiting} being read`}</td><td style={cell}>{t.accuracy === null ? '—' : `${t.accuracy}%`}</td>
                <td style={{ ...cell, textAlign: 'right' }}><button className="btn-secondary" aria-expanded={open === t.id} onClick={() => setOpen(open === t.id ? null : t.id)}>Samples</button></td>
              </tr>
              {open === t.id && <tr><td colSpan={6} style={{ padding: '0 8px' }}><Samples training={t} detail={named.get(t.field_code)?.field_type === 'detail'} run={run} /></td></tr>}
            </tbody>
          ))}
        </table>
      </div>
    </div>
  );
}
