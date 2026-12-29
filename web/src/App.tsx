import { BrowserRouter as Router, Routes, Route, NavLink, Navigate } from 'react-router-dom';
import { Settings as SettingsIcon, FileText, LogOut, Boxes, Truck, Flag, Building2, Users, BarChart3, Activity, Handshake, ListChecks, FileStack, UserCog, KeyRound, ClipboardCheck, LayoutDashboard } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import type { ReactNode } from 'react';
import './index.css';

import ReviewQueue from './components/ReviewQueue';
import DocumentDetail from './components/DocumentDetail';
import Settings from './components/Settings';
import Inventory from './components/Inventory';
import Suppliers from './components/Suppliers';
import Login from './components/Login';
import ProblemReports from './components/ProblemReports';
import Organization from './components/Organization';
import PlatformOrgs from './components/PlatformOrgs';
import PlatformPartners from './components/PlatformPartners';
import PartnerConsole from './components/PartnerConsole';
import FieldMaster from './components/FieldMaster';
import FieldSettings from './components/FieldSettings';
import PartnerSetup from './components/PartnerSetup';
import FieldMapping from './components/FieldMapping';
import PartnerUsers from './components/PartnerUsers';
import PartnerDashboard from './components/PartnerDashboard';
import PartnerScan from './components/PartnerScan';
import ReviewRechecks from './components/ReviewRechecks';
import ApiCredentials from './components/ApiCredentials';
import ChangePassword from './components/ChangePassword';
import { ClientAnalytics, OrgAnalytics, PlatformAnalytics } from './components/Analytics';
import WorkspaceSwitcher from './components/WorkspaceSwitcher';
import { AuthProvider, useAuth } from './auth/AuthContext';

function Item({ to, icon: Icon, children }: { to: string; icon: LucideIcon; children: ReactNode }) {
  return (
    <NavLink to={to} end={to === '/partner'} className={({ isActive }) => (isActive ? 'sidebar-link active' : 'sidebar-link')}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}><Icon size={18} /> {children}</div>
    </NavLink>
  );
}

function Shell() {
  const { user, signOut } = useAuth();
  const partnerAdmin = Boolean(user?.partner_id) && user?.partner_role !== 'user';
  // A login made only for the partner's portal has no bills to review.
  const portalOnly = Boolean(user?.partner_only);
  const home = portalOnly ? '/partner/dashboard' : '/queue';
  return (
    <div className="app-container">
      <aside className="sidebar glass-panel">
        <div style={{ padding: '0 16px', marginBottom: 24 }}>
          <h2 style={{ margin: 0, color: 'var(--primary-color)' }}>
            MediScan<span style={{ color: 'white' }}>OCR</span>
          </h2>
          <div className="text-muted" style={{ fontSize: 12 }}>Admin Console</div>
        </div>
        {user && !portalOnly && <WorkspaceSwitcher user={user} />}

        {!portalOnly && <>
          <Item to="/queue" icon={FileText}>Review Queue</Item>
          <Item to="/inventory" icon={Boxes}>Inventory</Item>
          <Item to="/suppliers" icon={Truck}>Suppliers</Item>
          <Item to="/settings" icon={SettingsIcon}>Integrations</Item>
          {user?.role === 'owner' && <Item to="/analytics" icon={BarChart3}>Analytics</Item>}
          <Item to="/organization" icon={Users}>Organization</Item>
        </>}
        {user?.partner_id && <Item to="/partner/dashboard" icon={LayoutDashboard}>Partner dashboard</Item>}
        {partnerAdmin && <Item to="/partner" icon={Handshake}>{user?.partner_name ?? 'Partner'} clients</Item>}
        {user?.partner_id && <Item to="/partner/setup" icon={FileStack}>Documents</Item>}
        {(partnerAdmin || user?.is_platform_admin) && <Item to="/fields" icon={ListChecks}>Field Master</Item>}
        {partnerAdmin && <>
          <Item to="/partner/keys" icon={KeyRound}>API credentials</Item>
          <Item to="/partner/users" icon={UserCog}>Users</Item>
        </>}
        {user?.is_platform_admin && <>
          <Item to="/admin/analytics" icon={Activity}>Platform analytics</Item>
          <Item to="/admin/orgs" icon={Building2}>Organizations</Item>
          <Item to="/admin/partners" icon={Handshake}>ERP partners</Item>
          <Item to="/admin/rechecks" icon={ClipboardCheck}>Partner rechecks</Item>
          <Item to="/admin/reports" icon={Flag}>Customer reports</Item>
        </>}

        <div style={{ marginTop: 'auto' }}>
          <div className="text-muted" style={{ padding: '0 16px', fontSize: 12, marginBottom: 8 }}>{user?.email}</div>
          <button className="sidebar-link" onClick={signOut} style={{ background: 'none', border: 'none', cursor: 'pointer', width: '100%', textAlign: 'left' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
              <LogOut size={18} /> Log out
            </div>
          </button>
        </div>
      </aside>

      <main className="main-content">
        <Routes>
          <Route path="/" element={<Navigate to={home} replace />} />
          <Route path="/queue" element={<ReviewQueue />} />
          <Route path="/documents/:id" element={<DocumentDetail />} />
          <Route path="/inventory" element={<Inventory />} />
          <Route path="/suppliers" element={<Suppliers />} />
          <Route path="/settings" element={<Settings />} />
          <Route path="/organization" element={<Organization />} />
          <Route path="/analytics" element={user?.role === 'owner' ? <OrgAnalytics /> : <Navigate to={home} replace />} />
          <Route path="/admin/analytics" element={user?.is_platform_admin ? <PlatformAnalytics /> : <Navigate to={home} replace />} />
          <Route path="/admin/analytics/:clientId" element={user?.is_platform_admin ? <ClientAnalytics /> : <Navigate to={home} replace />} />
          <Route path="/admin/orgs" element={user?.is_platform_admin ? <PlatformOrgs /> : <Navigate to={home} replace />} />
          <Route path="/partner" element={partnerAdmin ? <PartnerConsole /> : <Navigate to={home} replace />} />
          <Route path="/partner/dashboard" element={user?.partner_id ? <PartnerDashboard admin={partnerAdmin} /> : <Navigate to="/queue" replace />} />
          <Route path="/partner/scans/:scanId" element={user?.partner_id ? <PartnerScan /> : <Navigate to="/queue" replace />} />
          <Route path="/partner/setup" element={user?.partner_id ? <PartnerSetup admin={partnerAdmin} /> : <Navigate to="/queue" replace />} />
          <Route path="/partner/documents/:documentId/fields" element={partnerAdmin ? <FieldMapping /> : <Navigate to={home} replace />} />
          <Route path="/partner/users" element={partnerAdmin ? <PartnerUsers /> : <Navigate to={home} replace />} />
          <Route path="/partner/keys" element={partnerAdmin ? <ApiCredentials /> : <Navigate to={home} replace />} />
          <Route path="/fields" element={user?.is_platform_admin ? <FieldMaster scope="platform" /> : partnerAdmin ? <FieldMaster scope="partner" /> : <Navigate to={home} replace />} />
          <Route path="/partner/software/:softwareId/fields" element={partnerAdmin ? <FieldSettings /> : <Navigate to={home} replace />} />
          <Route path="/partner/clients/:orgId/software/:softwareId/fields" element={partnerAdmin ? <FieldSettings /> : <Navigate to={home} replace />} />
          <Route path="/admin/partners" element={user?.is_platform_admin ? <PlatformPartners /> : <Navigate to={home} replace />} />
          <Route path="/admin/rechecks" element={user?.is_platform_admin ? <ReviewRechecks /> : <Navigate to={home} replace />} />
          <Route path="/admin/reports" element={user?.is_platform_admin ? <ProblemReports /> : <Navigate to={home} replace />} />
          <Route path="*" element={<Navigate to={home} replace />} />
        </Routes>
      </main>
    </div>
  );
}

function Gate() {
  const { user, loading } = useAuth();
  if (loading) return <div className="text-muted" style={{ margin: 'auto' }}>Loading…</div>;
  if (!user) return <Login />;
  return user.must_change_password ? <ChangePassword /> : <Shell />;
}

export default function App() {
  return (
    <AuthProvider>
      <Router basename={import.meta.env.BASE_URL.replace(/\/$/, '')}>
        <Gate />
      </Router>
    </AuthProvider>
  );
}
