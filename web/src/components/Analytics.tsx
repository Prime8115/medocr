import { useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { ArrowLeft, BarChart3 } from 'lucide-react';

import {
  getClientAnalytics,
  getOrgAnalytics,
  getPlatformAnalytics,
  type OrgReport,
  type PlatformReport,
} from '../api/analytics';
import { errorDetail } from '../api/connectors';
import { Breakdown, DailyChart, PeriodPicker, ReaderSplit, StatTiles } from './AnalyticsParts';
import { num, when } from '../lib/analyticsFormat';

function useReport<T>(load: (days: number) => Promise<T>, deps: unknown[] = []) {
  const [days, setDays] = useState(30);
  const [report, setReport] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    let live = true;
    setLoading(true);
    setError(null);
    load(days)
      .then((r) => { if (live) setReport(r); })
      .catch((err) => { if (live) setError(errorDetail(err, 'Could not load analytics.')); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [days, ...deps]);
  return { days, setDays, report, error, loading };
}

function Header({ title, subtitle, days, setDays, back }: {
  title: string; subtitle: string; days: number; setDays: (d: number) => void; back?: string;
}) {
  return (
    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', gap: 16, flexWrap: 'wrap', marginBottom: 24 }}>
      <div>
        {back && (
          <Link to={back} className="text-muted" style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 13, marginBottom: 6 }}>
            <ArrowLeft size={14} /> All clients
          </Link>
        )}
        <h1 style={{ display: 'flex', alignItems: 'center', gap: 10, margin: 0 }}>
          <BarChart3 size={26} color="var(--primary-color)" /> {title}
        </h1>
        <div className="text-muted">{subtitle}</div>
      </div>
      <PeriodPicker days={days} onChange={setDays} />
    </div>
  );
}

function State({ loading, error }: { loading: boolean; error: string | null }) {
  if (error) return <div className="glass-card" style={{ color: 'var(--danger)' }}>{error}</div>;
  if (loading) return <div className="text-muted">Loading…</div>;
  return null;
}

function OrgView({ report }: { report: OrgReport }) {
  const org = report.org;
  return (
    <>
      {org && (
        <div className="glass-card" style={{ display: 'flex', gap: 24, flexWrap: 'wrap', fontSize: 14, marginBottom: 20 }}>
          <div><span className="text-muted">Plan</span><div style={{ fontWeight: 600 }}>{org.plan_label}</div></div>
          <div><span className="text-muted">Seats</span><div style={{ fontWeight: 600 }}>{org.seats_used} / {org.seats_allowed}</div></div>
          <div><span className="text-muted">Institutes</span><div style={{ fontWeight: 600 }}>{org.workspaces_used} / {org.workspaces_allowed}</div></div>
          <div><span className="text-muted">Valid until</span><div style={{ fontWeight: 600 }}>{org.valid_until ? when(org.valid_until) : 'No expiry'}</div></div>
          <div><span className="text-muted">Status</span><div style={{ fontWeight: 600, color: !org.is_active || org.expired ? 'var(--danger)' : 'var(--success)' }}>
            {!org.is_active ? 'Switched off' : org.expired ? 'Expired' : 'Active'}{org.over_limit ? ' · over plan limit' : ''}
          </div></div>
        </div>
      )}
      <StatTiles s={report.totals} />
      {report.totals.daily && <DailyChart daily={report.totals.daily} />}
      <ReaderSplit s={report.totals} />
      <Breakdown title="Institute-wise" nameLabel="Institute"
        rows={report.institutes.map((i) => ({ id: i.id, name: i.name, stats: i.stats }))} />
    </>
  );
}

/** Super admin: overall numbers, then one line per client. */
export function PlatformAnalytics() {
  const navigate = useNavigate();
  const { days, setDays, report, error, loading } = useReport<PlatformReport>((d) => getPlatformAnalytics({ days: d }));
  return (
    <div style={{ maxWidth: 1200 }}>
      <Header title="Platform analytics" days={days} setDays={setDays}
        subtitle={report ? `${report.period.from} to ${report.period.to} · every client, end to end` : 'Every client, end to end'} />
      <State loading={loading && !report} error={error} />
      {report && (
        <>
          <div className="glass-card" style={{ display: 'flex', gap: 24, flexWrap: 'wrap', fontSize: 14, marginBottom: 20 }}>
            <div><span className="text-muted">Clients</span><div style={{ fontWeight: 600 }}>{num(report.platform.organisations)} ({num(report.platform.active_organisations)} active)</div></div>
            <div><span className="text-muted">Clients using it this period</span><div style={{ fontWeight: 600 }}>{num(report.platform.clients_with_activity)}</div></div>
            <div><span className="text-muted">Institutes</span><div style={{ fontWeight: 600 }}>{num(report.platform.workspaces)}</div></div>
            <div><span className="text-muted">Users</span><div style={{ fontWeight: 600 }}>{num(report.platform.users)}</div></div>
          </div>
          <StatTiles s={report.totals} />
          {report.totals.daily && <DailyChart daily={report.totals.daily} />}
          <ReaderSplit s={report.totals} />
          <Breakdown title="Client-wise" nameLabel="Client"
            onSelect={(r) => navigate(`/admin/analytics/${r.id}`)}
            rows={report.clients.map((c) => ({
              id: c.id, name: c.name, stats: c.stats,
              sub: c.licence
                ? `${c.licence.plan_label} · ${c.workspaces} institute${c.workspaces === 1 ? '' : 's'}${!c.licence.is_active ? ' · switched off' : c.licence.expired ? ' · expired' : ''}`
                : 'Single workspace, no organisation',
            }))} />
        </>
      )}
    </div>
  );
}

/** Super admin: one client, institute by institute. */
export function ClientAnalytics() {
  const { clientId = '' } = useParams();
  const { days, setDays, report, error, loading } = useReport<OrgReport>((d) => getClientAnalytics(clientId, { days: d }), [clientId]);
  const name = report?.org?.name ?? report?.institutes[0]?.name ?? 'Client';
  return (
    <div style={{ maxWidth: 1200 }}>
      <Header title={name} back="/admin/analytics" days={days} setDays={setDays}
        subtitle={report ? `${report.period.from} to ${report.period.to} · institute-wise` : 'Institute-wise'} />
      <State loading={loading && !report} error={error} />
      {report && <OrgView report={report} />}
    </div>
  );
}

/** Organisation admin: their own institutes. */
export function OrgAnalytics() {
  const { days, setDays, report, error, loading } = useReport<OrgReport>((d) => getOrgAnalytics({ days: d }));
  return (
    <div style={{ maxWidth: 1200 }}>
      <Header title="Analytics" days={days} setDays={setDays}
        subtitle={report ? `${report.org?.name ?? report.institutes[0]?.name ?? ''} · ${report.period.from} to ${report.period.to} · institute-wise` : 'Institute-wise'} />
      <State loading={loading && !report} error={error} />
      {report && <OrgView report={report} />}
    </div>
  );
}
