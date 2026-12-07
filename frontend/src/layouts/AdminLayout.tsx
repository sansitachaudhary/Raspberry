import React, { useEffect, useRef, useState } from 'react';
import { NavLink, Outlet, useNavigate } from 'react-router-dom';
import {
  BarChart3,
  Boxes,
  ClipboardList,
  LayoutDashboard,
  LogOut,
  Menu,
  Package,
  Settings,
  Store,
  Tag,
  X,
  QrCode,
} from 'lucide-react';
import { BrandLogo } from '@/components/common/BrandLogo';
import { ApiStatusBanner } from '@/components/common/ApiStatusBanner';
import { DisclaimerBanner } from '@/components/common/DisclaimerBanner';
import { RoleSwitcher } from '@/components/common/RoleSwitcher';
import { useAppStore } from '@/store/useAppStore';
import { MobileHeader } from '@/components/mobile/MobileHeader';
import { MobilePageContainer } from '@/components/mobile/MobilePageContainer';

const ADMIN_NAV = [
  { to: '/admin/overview', label: 'Overview', icon: LayoutDashboard },
  { to: '/admin/analytics', label: 'Analytics', icon: BarChart3 },
  { to: '/admin/products', label: 'Products', icon: Package },
  { to: '/admin/inventory', label: 'Inventory', icon: Boxes },
  { to: '/admin/orders', label: 'Orders', icon: ClipboardList },
  { to: '/admin/pickup', label: 'Pickup', icon: QrCode },
  { to: '/admin/pantries', label: 'Pantries', icon: Store },
  { to: '/admin/offers', label: 'Offers', icon: Tag },
  { to: '/admin/settings', label: 'Settings', icon: Settings },
];

export const AdminLayout: React.FC = () => {
  const navigate = useNavigate();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const sidebarRef = useRef<HTMLElement>(null);
  const adminAccount = useAppStore((s) => s.adminAccount);
  const logout = useAppStore((s) => s.logout);

  useEffect(() => {
    if (!sidebarOpen) return;
    const previouslyFocused = document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null;
    const previousOverflow = document.body.style.overflow;
    const getFocusable = () => sidebarRef.current?.querySelectorAll<HTMLElement>(
      'a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])'
    );
    document.body.style.overflow = 'hidden';
    sidebarRef.current?.focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setSidebarOpen(false);
        return;
      }
      if (event.key !== 'Tab') return;
      const controls = getFocusable();
      if (!controls?.length) {
        event.preventDefault();
        sidebarRef.current?.focus();
        return;
      }
      const first = controls[0];
      const last = controls[controls.length - 1];
      if (event.shiftKey && (document.activeElement === first || document.activeElement === sidebarRef.current)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.body.style.overflow = previousOverflow;
      document.removeEventListener('keydown', onKeyDown);
      previouslyFocused?.focus();
    };
  }, [sidebarOpen]);

  const renderLinks = (onClick?: () => void) => (
    <nav className="space-y-1">
      {ADMIN_NAV.map(({ to, label, icon: Icon }) => (
        <NavLink
          key={to}
          to={to}
          onClick={onClick}
          className={({ isActive }) =>
            `flex min-h-11 items-center gap-3 rounded-control px-3.5 py-2.5 text-sm font-semibold transition-colors ${
              isActive
                ? 'bg-brand-orange-strong text-white shadow-xs'
                : 'text-ink-secondary hover:bg-surface-subtle hover:text-ink-primary'
            }`
          }
        >
          <Icon className="h-4 w-4 shrink-0" />
          <span>{label}</span>
        </NavLink>
      ))}
    </nav>
  );

  return (
    <div className="min-h-screen bg-surface-canvas flex flex-col">
      <DisclaimerBanner />
      <div className="flex flex-1">
        {/* Desktop Sidebar */}
        <aside className="hidden w-64 shrink-0 border-r border-surface-border bg-white lg:flex lg:flex-col">
          <div className="border-b border-surface-border px-5 py-4">
            <BrandLogo to="/admin/overview" subtitle="Operations & SaaS Admin" />
          </div>
          <div className="flex-1 overflow-y-auto px-3.5 py-5">{renderLinks()}</div>
          <div className="border-t border-surface-border p-4">
            <div className="rounded-xl bg-surface-subtle p-3">
              <p className="text-xs font-bold text-ink-primary">
                {adminAccount?.name || 'Kavya Nair'}
              </p>
              <p className="text-[11px] text-ink-muted">
                {adminAccount?.title || 'Campus Retail Ops Lead'}
              </p>
            </div>
          </div>
        </aside>

        {/* Mobile Sidebar Drawer */}
        {sidebarOpen && (
          <div
            className="fixed inset-0 z-50 flex bg-ink-primary/40 lg:hidden"
            role="presentation"
            onClick={() => setSidebarOpen(false)}
          >
            <aside
              ref={sidebarRef}
              tabIndex={-1}
              className="safe-area-top safe-area-bottom flex h-full w-[min(19rem,88vw)] flex-col bg-white shadow-elevated"
              role="dialog"
              aria-modal="true"
              aria-label="Admin navigation menu"
              onClick={(e) => e.stopPropagation()}
            >
              <div className="flex items-center justify-between border-b border-surface-border px-4 py-4">
                <BrandLogo to="/admin/overview" compact />
                <button
                  type="button"
                  onClick={() => setSidebarOpen(false)}
                  aria-label="Close navigation"
                  className="touch-target rounded-xl text-ink-muted hover:bg-surface-subtle"
                >
                  <X className="h-5 w-5" />
                </button>
              </div>
              <div className="flex-1 overflow-y-auto px-3 py-4">
                {renderLinks(() => setSidebarOpen(false))}
              </div>
              <div className="border-t border-surface-border p-3">
                <div className="mb-3 flex items-center justify-between gap-2">
                  <div className="min-w-0">
                    <p className="truncate text-xs font-bold text-ink-primary">{adminAccount?.name || 'Kavya Nair'}</p>
                    <p className="truncate text-[11px] text-ink-muted">{adminAccount?.title || 'Campus Retail Ops Lead'}</p>
                  </div>
                  <button type="button" onClick={() => { setSidebarOpen(false); logout(); navigate('/'); }} aria-label="Sign out" className="touch-target shrink-0 rounded-xl text-ink-secondary hover:bg-surface-subtle"><LogOut className="h-4 w-4" /></button>
                </div>
                <p className="mb-2 px-1 text-[11px] font-semibold uppercase tracking-wide text-ink-muted">Switch demo role</p>
                <RoleSwitcher />
              </div>
            </aside>
          </div>
        )}

        {/* Main Panel */}
        <div className="flex min-w-0 flex-1 flex-col">
          <MobileHeader
            title="Campus Pantry Control Center"
            subtitle="Gautam Buddha University & Partner Campuses"
            className="sticky top-0 z-20 border-b border-surface-border bg-white/95 backdrop-blur-md lg:hidden"
            safeArea={false}
            leading={<button type="button" onClick={() => setSidebarOpen(true)} aria-label="Open admin navigation" aria-expanded={sidebarOpen} className="touch-target -ml-2 rounded-xl border border-surface-border text-ink-secondary hover:bg-surface-subtle"><Menu className="h-5 w-5" /></button>}
            actions={<div className="hidden sm:block"><RoleSwitcher /></div>}
          />

          <header className="safe-area-top sticky top-0 z-20 hidden items-center justify-between gap-3 border-b border-surface-border bg-white/95 px-4 py-3 backdrop-blur-md sm:px-6 lg:flex">
            <div className="flex items-center gap-3">
              <div>
                <h1 className="text-sm font-bold text-ink-primary sm:text-base">
                  Campus Pantry Control Center
                </h1>
                <p className="hidden text-xs text-ink-muted sm:block">
                  Gautam Buddha University & Partner Campuses
                </p>
              </div>
            </div>

            <div className="flex items-center gap-2.5">
              <RoleSwitcher />
              <button
                type="button"
                onClick={() => {
                  logout();
                  navigate('/');
                }}
                title="Sign out"
                aria-label="Sign out"
                className="touch-target rounded-control border border-surface-border text-ink-secondary hover:bg-surface-subtle hover:text-ink-primary"
              >
                <LogOut className="h-4 w-4" />
              </button>
            </div>
          </header>

          <MobilePageContainer className="!py-4 sm:!py-6">
            <ApiStatusBanner />
            <Outlet />
          </MobilePageContainer>
        </div>
      </div>
    </div>
  );
};
