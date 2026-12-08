import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowRight,
  CalendarCheck,
  CheckCircle2,
  Clock,
  PackageCheck,
  QrCode,
} from 'lucide-react';
import { useAppStore } from '@/store/useAppStore';
import { isApiMode } from '@/services/apiClient';
import { isAwaitingPickup } from '@/utils/orderStatus';
import { Badge } from '@/components/common/Badge';
import { Button } from '@/components/common/Button';
import { Card } from '@/components/common/Card';
import { formatDateTime, formatINR, getInventoryStatus } from '@/utils/format';

export const AttendantOverviewPage: React.FC = () => {
  const navigate = useNavigate();
  const pantries = useAppStore((s) => s.pantries);
  const orders = useAppStore((s) => s.orders);
  const inventory = useAppStore((s) => s.inventory);
  const products = useAppStore((s) => s.products);
  const attendantAccount = useAppStore((s) => s.attendantAccount);

  const activePantryId = attendantAccount?.assignedPantryId || pantries[0]?.id;
  const pantry = pantries.find((p) => p.id === activePantryId);

  const pantryOrders = orders.filter((o) => o.pantryId === activePantryId);
  const readyOrders = pantryOrders.filter(isAwaitingPickup);
  const markOrderReady = useAppStore((s) => s.markOrderReady);
  const [readyingId, setReadyingId] = useState<string | null>(null);
  const collectedOrders = pantryOrders.filter((o) => o.collectionStatus === 'collected');
  const today = new Date();
  const collectedToday = collectedOrders.filter((order) => {
    const collectedAt = new Date(order.collectedAt || order.createdAt);
    return collectedAt.getFullYear() === today.getFullYear() &&
      collectedAt.getMonth() === today.getMonth() &&
      collectedAt.getDate() === today.getDate();
  });

  const pantryAlerts = inventory
    .filter((i) => i.pantryId === activePantryId)
    .filter((i) => getInventoryStatus(i) !== 'in_stock');

  return (
    <div className="space-y-6">
      {/* Header Card */}
      <Card className="p-4 sm:p-6">
        <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant={pantry?.status === 'open' ? 'success' : 'warning'}>
                {pantry?.status === 'open' ? 'Counter Open' : pantry?.status === 'maintenance' ? 'Maintenance' : 'Counter Closed'}
              </Badge>
              <span className="font-mono text-xs font-semibold text-ink-muted">
                {pantry?.code}
              </span>
            </div>
            <h1 className="mt-1.5 text-2xl font-extrabold text-ink-primary">
              {pantry?.name || 'Pantry Counter'}
            </h1>
            <p className="text-xs text-ink-secondary">
              {[pantry?.location, attendantAccount?.shift ? `Shift: ${attendantAccount.shift}` : ''].filter(Boolean).join(' • ')}
            </p>
          </div>
          <Button
            size="lg"
            onClick={() => navigate('/attendant/scan')}
            leftIcon={<QrCode className="h-5 w-5" />}
          >
            Scan Customer Receipt
          </Button>
        </div>
      </Card>

      {/* Metrics */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-2 sm:gap-4 xl:grid-cols-4">
        <Card className="p-5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase text-ink-muted">
              Awaiting Pickup
            </span>
            <Clock className="h-5 w-5 text-brand-orange-hover" />
          </div>
          <p className="mt-2 text-3xl font-extrabold text-ink-primary">{readyOrders.length}</p>
          <p className="mt-1 text-xs text-ink-secondary">Paid orders ready at counter</p>
        </Card>

        <Card className="p-5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase text-ink-muted">
              Collected Today
            </span>
            <CheckCircle2 className="h-5 w-5 text-status-success" />
          </div>
          <p className="mt-2 text-3xl font-extrabold text-ink-primary">
            {collectedToday.length}
          </p>
          <p className="mt-1 text-xs text-ink-secondary">Verified handovers today</p>
        </Card>

        <Card className="p-5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase text-ink-muted">Completed Total</span>
            <CalendarCheck className="h-5 w-5 text-status-success" />
          </div>
          <p className="mt-2 text-3xl font-extrabold text-ink-primary">{collectedOrders.length}</p>
          <p className="mt-1 text-xs text-ink-secondary">All recorded handovers</p>
        </Card>

        <Card className="p-5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase text-ink-muted">
              Shelf Alerts
            </span>
            <AlertTriangle className="h-5 w-5 text-status-warning" />
          </div>
          <p className="mt-2 text-3xl font-extrabold text-ink-primary">
            {pantryAlerts.length}
          </p>
          <p className="mt-1 text-xs text-ink-secondary">Low stock / out / expired SKUs</p>
        </Card>
      </div>

      {/* Ready for Collection Queue */}
      <div className="grid gap-6 lg:grid-cols-12">
        <Card className="min-w-0 p-4 sm:p-5 lg:col-span-7 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-base font-extrabold text-ink-primary">
              Ready for Collection Queue
            </h2>
            <Badge variant="orange">{readyOrders.length} pending</Badge>
          </div>

          {readyOrders.length === 0 ? (
            <div className="space-y-3">
              <p className="rounded-xl bg-surface-subtle p-5 text-center text-sm text-ink-secondary" role="status">
                No pending pickups at {pantry?.name} right now. Scan a receipt when a student is ready to collect.
              </p>
              <Button className="w-full" onClick={() => navigate('/attendant/scan')} leftIcon={<QrCode className="h-4 w-4" />}>
                Scan or enter a receipt
              </Button>
            </div>
          ) : (
            <div className="space-y-3">
              {readyOrders.map((order) => (
                <div
                  key={order.id}
                  className="flex min-w-0 flex-col justify-between gap-3 rounded-xl border border-surface-border bg-surface-canvas p-3 sm:p-4 sm:flex-row sm:items-center"
                >
                  <div className="min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-xs font-bold text-ink-primary">
                        {order.receiptCode}
                      </span>
                      <span className="text-xs text-ink-muted">• {order.studentName}</span>
                    </div>
                    <p className="mt-1 text-xs text-ink-secondary">
                      {order.items.map((i) => `${i.quantity}× ${i.name}`).join(', ')}
                    </p>
                    <p className="mt-0.5 text-[11px] text-ink-muted">
                      {formatDateTime(order.createdAt)} • {formatINR(order.totalAmount)}
                    </p>
                  </div>
                  {order.collectionStatus === 'preparing' ? (
                    <Button
                      size="sm"
                      variant="secondary"
                      isLoading={readyingId === order.id}
                      onClick={() => {
                        setReadyingId(order.id);
                        void markOrderReady(order.id).finally(() => setReadyingId(null));
                      }}
                      leftIcon={<PackageCheck className="h-4 w-4" />}
                    >
                      Mark ready
                    </Button>
                  ) : (
                    <Button
                      size="sm"
                      onClick={() =>
                        // API mode needs the student's QR: receipt numbers aren't accepted on their own.
                        navigate('/attendant/scan', isApiMode() ? undefined : { state: { prefillCode: order.receiptCode } })
                      }
                      leftIcon={<PackageCheck className="h-4 w-4" />}
                      rightIcon={<ArrowRight className="h-3.5 w-3.5" />}
                    >
                      Verify & Handover
                    </Button>
                  )}
                </div>
              ))}
            </div>
          )}
        </Card>

        {/* Shelf Replenishment Notices */}
        <Card className="min-w-0 p-4 sm:p-5 lg:col-span-5 space-y-4">
          <h2 className="text-base font-extrabold text-ink-primary">
            Counter Shelf Notices
          </h2>
          {pantryAlerts.length === 0 ? (
            <p className="text-sm text-ink-muted">All shelf items are adequately stocked.</p>
          ) : (
            <div className="space-y-2.5">
              {pantryAlerts.slice(0, 6).map((inv) => {
                const prod = products.find((p) => p.id === inv.productId);
                const status = getInventoryStatus(inv);
                return (
                  <div
                    key={inv.id}
                    className="flex items-center justify-between rounded-xl border border-surface-border px-3.5 py-2.5"
                  >
                    <div className="min-w-0 pr-2">
                      <p className="truncate text-xs font-bold text-ink-primary">
                        {prod?.name || inv.productId}
                      </p>
                      <p className="text-[11px] text-ink-muted">
                        Qty: {inv.availableQty} • Exp: {inv.expiryDate}
                      </p>
                    </div>
                    <Badge variant={status === 'low_stock' ? 'warning' : 'danger'}>
                      {status.replace('_', ' ')}
                    </Badge>
                  </div>
                );
              })}
            </div>
          )}
        </Card>
      </div>
    </div>
  );
};
