import React, { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Eye, PackageCheck, QrCode, Search } from 'lucide-react';
import { CollectionStatus, Order } from '@/types';
import { useAppStore } from '@/store/useAppStore';
import { Badge } from '@/components/common/Badge';
import { Button } from '@/components/common/Button';
import { Card } from '@/components/common/Card';
import { Modal } from '@/components/common/Modal';
import { EmptyState } from '@/components/common/EmptyState';
import { formatDateTime, formatINR } from '@/utils/format';
import { orderStatusBadge } from '@/utils/orderStatus';

export const AdminOrdersPage: React.FC = () => {
  const orders = useAppStore((s) => s.orders);
  const markOrderReady = useAppStore((s) => s.markOrderReady);
  const navigate = useNavigate();
  const [readyingId, setReadyingId] = useState<string | null>(null);
  const handleMarkReady = async (orderId: string) => {
    setReadyingId(orderId);
    await markOrderReady(orderId);
    setReadyingId(null);
  };
  const canMarkReady = (order: Order) => order.paymentStatus === 'paid' && order.collectionStatus === 'preparing';
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<'all' | CollectionStatus>(
    'all'
  );
  const [selectedOrder, setSelectedOrder] = useState<Order | null>(null);

  const filteredOrders = useMemo(() => {
    const q = search.trim().toLowerCase();
    return orders.filter((o) => {
      const matchesStatus =
        statusFilter === 'all' || o.collectionStatus === statusFilter;
      const matchesSearch =
        !q ||
        o.id.toLowerCase().includes(q) ||
        o.receiptCode.toLowerCase().includes(q) ||
        o.studentName.toLowerCase().includes(q) ||
        o.pantryName.toLowerCase().includes(q);
      return matchesStatus && matchesSearch;
    }).sort((a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime());
  }, [orders, search, statusFilter]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-extrabold text-ink-primary">Order Management</h2>
          <p className="text-sm text-ink-secondary">
            Search by Order ID or receipt code, mark packed orders ready, and inspect itemized receipts
          </p>
        </div>
        <Button size="sm" onClick={() => navigate('/admin/pickup')} leftIcon={<QrCode className="h-4 w-4" />}>
          Scan receipt for pickup
        </Button>
      </div>

      <Card className="p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="relative flex-1 min-w-[220px]">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-muted" />
            <input
              aria-label="Search orders by order ID, receipt, student, or pantry"
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search Order ID (e.g. ORD-2612-8421), student, or pantry..."
              className="w-full rounded-xl border border-surface-border py-2 pl-9 pr-3 text-sm focus:border-brand-orange-strong focus:outline-none"
            />
          </div>

          <div className="flex flex-wrap gap-1.5">
            {(
              [
                { id: 'all', label: 'All Orders' },
                { id: 'preparing', label: 'Being Packed' },
                { id: 'ready_for_collection', label: 'Ready for Collection' },
                { id: 'collected', label: 'Collected' },
                { id: 'cancelled', label: 'Cancelled' },
              ] as const
            ).map((opt) => (
              <button
                key={opt.id}
                type="button"
                aria-pressed={statusFilter === opt.id}
                onClick={() => setStatusFilter(opt.id)}
                className={`rounded-xl px-3 py-1.5 text-xs font-bold transition ${
                  statusFilter === opt.id
                    ? 'bg-brand-orange-strong text-white'
                    : 'bg-surface-subtle text-ink-secondary hover:text-ink-primary'
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>
      </Card>

      <p role="status" className="text-xs text-ink-secondary">Showing {filteredOrders.length} of {orders.length} orders.</p>
      {filteredOrders.length === 0 ? <EmptyState title="No matching orders" description="Try another search or collection status filter." actionLabel="Clear filters" onAction={() => { setSearch(''); setStatusFilter('all'); }} /> : <>
      <div className="space-y-3 xl:hidden">
        {filteredOrders.map((order) => (
          <Card key={`mobile-${order.id}`} className="space-y-3 p-4">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="break-all font-mono text-xs font-bold text-ink-primary">{order.id}</p>
                <p className="text-xs text-ink-muted">Receipt {order.receiptCode}</p>
              </div>
              <p className="shrink-0 font-extrabold text-ink-primary">{formatINR(order.totalAmount)}</p>
            </div>
            <div className="grid grid-cols-2 gap-x-3 gap-y-2 text-xs">
              <div className="min-w-0"><p className="text-ink-muted">Student</p><p className="break-words font-semibold text-ink-primary">{order.studentName}</p></div>
              <div className="min-w-0"><p className="text-ink-muted">Pantry</p><p className="break-words font-semibold text-ink-primary">{order.pantryName}</p></div>
              <div><p className="text-ink-muted">Payment</p><Badge variant={order.paymentStatus === 'paid' ? 'success' : order.paymentStatus === 'pending' ? 'warning' : 'danger'}>{order.paymentStatus.toUpperCase()}</Badge></div>
              <div><p className="text-ink-muted">Collection</p><Badge variant={orderStatusBadge(order).variant}>{orderStatusBadge(order).label}</Badge></div>
            </div>
            <div className="flex items-center justify-between border-t border-surface-border pt-2">
              <p className="text-xs text-ink-muted">{formatDateTime(order.createdAt)}</p>
              <div className="flex gap-2">
                {canMarkReady(order) && <Button size="sm" isLoading={readyingId === order.id} onClick={() => void handleMarkReady(order.id)} leftIcon={<PackageCheck className="h-3.5 w-3.5" />}>Mark ready</Button>}
                <Button size="sm" variant="outline" onClick={() => setSelectedOrder(order)} leftIcon={<Eye className="h-3.5 w-3.5" />}>Inspect</Button>
              </div>
            </div>
          </Card>
        ))}
      </div>

      <Card padding="none" className="hidden overflow-hidden xl:block">
        <div className="overflow-x-auto">
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">Order ID</th>
                <th scope="col">Student</th>
                <th scope="col">Pantry</th>
                <th scope="col">Amount</th>
                <th scope="col">Payment</th>
                <th scope="col">Collection</th>
                <th scope="col">Created</th>
                <th scope="col" className="text-right">Details</th>
              </tr>
            </thead>
            <tbody>
              {filteredOrders.map((order) => (
                <tr key={order.id} className="hover:bg-surface-canvas/70">
                  <td className="px-4 py-3">
                    <p className="font-mono text-xs font-bold text-ink-primary">{order.id}</p>
                    <p className="text-[11px] text-ink-muted">{order.receiptCode}</p>
                  </td>
                  <td className="px-4 py-3">
                    <p className="font-semibold text-ink-primary">{order.studentName}</p>
                    <p className="text-xs text-ink-muted">{order.studentEmail}</p>
                  </td>
                  <td className="px-4 py-3 text-xs font-medium text-ink-secondary">
                    {order.pantryName}
                  </td>
                  <td className="px-4 py-3 font-extrabold text-ink-primary">
                    {formatINR(order.totalAmount)}
                  </td>
                  <td className="px-4 py-3">
                    <Badge variant={order.paymentStatus === 'paid' ? 'success' : order.paymentStatus === 'pending' ? 'warning' : 'danger'}>{order.paymentStatus.toUpperCase()}</Badge>
                  </td>
                  <td className="px-4 py-3">
                    <Badge variant={orderStatusBadge(order).variant}>{orderStatusBadge(order).label}</Badge>
                  </td>
                  <td className="px-4 py-3 text-xs text-ink-muted">
                    {formatDateTime(order.createdAt)}
                  </td>
                  <td className="space-x-2 whitespace-nowrap px-4 py-3 text-right">
                    {canMarkReady(order) && (
                      <Button
                        size="sm"
                        isLoading={readyingId === order.id}
                        onClick={() => void handleMarkReady(order.id)}
                        leftIcon={<PackageCheck className="h-3.5 w-3.5" />}
                      >
                        Mark ready
                      </Button>
                    )}
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => setSelectedOrder(order)}
                      leftIcon={<Eye className="h-3.5 w-3.5" />}
                    >
                      Inspect
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      </>}

      <Modal
        isOpen={Boolean(selectedOrder)}
        onClose={() => setSelectedOrder(null)}
        title={selectedOrder ? `Order ${selectedOrder.id}` : ''}
        subtitle={
          selectedOrder
            ? `${selectedOrder.pantryName} • TXN ${selectedOrder.transactionId}`
            : ''
        }
      >
        {selectedOrder && (
          <div className="space-y-4">
            <div className="flex flex-wrap gap-2">
              <Badge variant="neutral">Receipt: {selectedOrder.receiptCode}</Badge>
              <Badge variant="success">Payment: {selectedOrder.paymentStatus}</Badge>
              <Badge variant={orderStatusBadge(selectedOrder).variant}>{orderStatusBadge(selectedOrder).label}</Badge>
            </div>

            <div className="divide-y divide-surface-border rounded-xl border border-surface-border">
              {selectedOrder.items.map((item) => (
                <div
                  key={item.productId}
                  className="flex items-center justify-between px-4 py-2.5 text-xs"
                >
                  <span className="font-semibold text-ink-primary">
                    {item.quantity} × {item.name} ({item.unit})
                  </span>
                  <span className="font-bold">{formatINR(item.lineTotal)}</span>
                </div>
              ))}
            </div>

            <div className="space-y-1 text-xs">
              <div className="flex justify-between text-ink-secondary">
                <span>Delivery Fee</span>
                <span className="font-semibold text-status-success">₹0</span>
              </div>
              <div className="flex justify-between text-ink-secondary">
                <span>Taxes (GST)</span>
                <span>{formatINR(selectedOrder.taxAmount)}</span>
              </div>
              <div className="flex justify-between border-t border-surface-border pt-2 text-sm font-extrabold text-ink-primary">
                <span>Total Paid</span>
                <span>{formatINR(selectedOrder.totalAmount)}</span>
              </div>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
};
