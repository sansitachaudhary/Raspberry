import React, { useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  Boxes,
  IndianRupee,
  Package,
  ShoppingBag,
  Store,
  Clock3,
  TrendingUp,
  Users,
} from 'lucide-react';
import { adminService } from '@/services/adminService';
import { useAppStore } from '@/store/useAppStore';
import { isAwaitingPickup, orderStatusBadge } from '@/utils/orderStatus';
import { Badge } from '@/components/common/Badge';
import { Button } from '@/components/common/Button';
import { Card } from '@/components/common/Card';
import { StatCard } from '@/components/admin/StatCard';
import {
  formatDateTime,
  formatINR,
  getDaysUntilExpiry,
  getInventoryStatus,
} from '@/utils/format';

export const AdminOverviewPage: React.FC = () => {
  const navigate = useNavigate();
  const orders = useAppStore((s) => s.orders);
  const students = useAppStore((s) => s.students);
  const products = useAppStore((s) => s.products);
  const inventory = useAppStore((s) => s.inventory);
  const pantries = useAppStore((s) => s.pantries);

  const pendingOrders = orders.filter(isAwaitingPickup);
  const recentOrders = [...orders].sort((a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime()).slice(0, 5);

  const metrics = useMemo(
    () => adminService.computeOverviewMetrics(orders, students, products, inventory),
    [orders, students, products, inventory]
  );

  const alertRows = useMemo(() => {
    return inventory
      .map((inv) => {
        const product = products.find((p) => p.id === inv.productId);
        const pantry = pantries.find((p) => p.id === inv.pantryId);
        const status = getInventoryStatus(inv);
        const days = getDaysUntilExpiry(inv.expiryDate);
        const nearingExpiry = days >= 0 && days <= 14;
        const hasDiscrepancy = Boolean(inv.discrepancyCount && inv.discrepancyCount > 0);
        return {
          inv,
          product,
          pantry,
          status,
          days,
          nearingExpiry,
          hasDiscrepancy,
        };
      })
      .filter(
        (r) =>
          r.status !== 'in_stock' || r.nearingExpiry || r.hasDiscrepancy
      )
      .slice(0, 8);
  }, [inventory, products, pantries]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-2xl font-extrabold text-ink-primary">Operations Overview</h2>
          <p className="text-sm text-ink-secondary">
            Current campus pantry KPIs, stock health, and replenishment alerts
          </p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={() => navigate('/admin/analytics')}>
            View Sales Charts
          </Button>
          <Button size="sm" onClick={() => navigate('/admin/inventory')}>
            Manage Inventory
          </Button>
        </div>
      </div>

      {/* 6 Core KPI Cards */}
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          title="Total Sales"
          value={formatINR(metrics.totalSales)}
          subtitle="Paid campus pantry transactions"
          icon={<IndianRupee className="h-5 w-5" />}
          accent="orange"
        />
        <StatCard
          title="Total Orders"
          value={metrics.totalOrders}
          subtitle="Paid orders in the prototype records"
          icon={<ShoppingBag className="h-5 w-5" />}
          accent="blue"
        />
        <StatCard
          title="Average Order Value"
          value={formatINR(metrics.averageOrderValue)}
          subtitle="Per verified student basket"
          icon={<TrendingUp className="h-5 w-5" />}
          accent="green"
        />
        <StatCard
          title="Active Verified Students"
          value={metrics.activeStudents}
          subtitle={`${students.length} total registered students`}
          icon={<Users className="h-5 w-5" />}
          accent="blue"
        />
        <StatCard
          title="Active Catalog Products"
          value={metrics.totalProducts}
          subtitle="Snacks, beverages & student bundles"
          icon={<Package className="h-5 w-5" />}
          accent="orange"
        />
        <StatCard
          title="Inventory Availability"
          value={`${metrics.inventoryAvailabilityPct}%`}
          subtitle={`${metrics.lowStockCount} low stock • ${metrics.outOfStockCount} out of stock`}
          icon={<Boxes className="h-5 w-5" />}
          accent="amber"
        />
        <StatCard
          title="Campus Pantries"
          value={pantries.length}
          subtitle={`${pantries.filter((pantry) => pantry.status === 'open').length} currently open`}
          icon={<Store className="h-5 w-5" />}
          accent="blue"
        />
        <StatCard
          title="Pending Pickups"
          value={pendingOrders.length}
          subtitle="Paid orders awaiting collection"
          icon={<Clock3 className="h-5 w-5" />}
          accent="amber"
        />
      </div>

      {/* Low Stock, Expiry & Discrepancy Alerts */}
      <div className="grid gap-6 lg:grid-cols-12">
        <Card className="p-5 lg:col-span-7 space-y-4">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-2">
              <AlertTriangle className="h-5 w-5 text-status-warning" />
              <h3 className="text-base font-extrabold text-ink-primary">
                Low Stock, Expiry & Discrepancy Alerts
              </h3>
            </div>
            <Button variant="ghost" size="sm" onClick={() => navigate('/admin/inventory')}>
              Open Inventory
            </Button>
          </div>

          {alertRows.length === 0 ? <p role="status" className="rounded-control bg-surface-subtle p-4 text-sm text-ink-secondary">No stock, expiry or discrepancy alerts need attention.</p> : <div className="space-y-2.5">
            {alertRows.map((row) => {
              const recommendedRestock = Math.max(
                15,
                row.inv.reorderThreshold * 3 - row.inv.availableQty
              );
              return (
                <div
                  key={row.inv.id}
                  className="flex flex-col justify-between gap-2 rounded-xl border border-surface-border bg-surface-canvas px-4 py-3 sm:flex-row sm:items-center"
                >
                  <div>
                    <p className="text-sm font-bold text-ink-primary">
                      {row.product?.name}
                    </p>
                    <p className="text-xs text-ink-muted">
                      {row.pantry?.name} • Qty: {row.inv.availableQty} (Threshold:{' '}
                      {row.inv.reorderThreshold}) • Exp: {row.inv.expiryDate}
                    </p>
                    {row.hasDiscrepancy && (
                      <p className="mt-0.5 text-[11px] font-semibold text-status-danger">
                        Discrepancy ({row.inv.discrepancyCount} units): {row.inv.discrepancyNote}
                      </p>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {row.status === 'expired' && <Badge variant="danger">Expired</Badge>}
                    {row.status === 'out_of_stock' && (
                      <Badge variant="danger">Out of Stock</Badge>
                    )}
                    {row.status === 'low_stock' && (
                      <Badge variant="warning">Low Stock</Badge>
                    )}
                    {row.nearingExpiry && row.status !== 'expired' && (
                      <Badge variant="warning">Expires in {row.days}d</Badge>
                    )}
                    <Badge variant="info">Restock +{recommendedRestock}</Badge>
                  </div>
                </div>
              );
            })}
          </div>}
        </Card>

        {/* Recent Orders Snapshot */}
        <Card className="p-5 lg:col-span-5 space-y-4">
          <div className="flex items-center justify-between">
            <h3 className="text-base font-extrabold text-ink-primary">Recent Orders</h3>
            <Button variant="ghost" size="sm" onClick={() => navigate('/admin/orders')}>
              View All
            </Button>
          </div>
          {recentOrders.length === 0 ? <p role="status" className="rounded-control bg-surface-subtle p-4 text-sm text-ink-secondary">No orders have been recorded yet.</p> : <div className="space-y-2.5">
            {recentOrders.map((order) => (
              <div
                key={order.id}
                className="flex items-center justify-between rounded-xl border border-surface-border px-3.5 py-2.5"
              >
                <div>
                  <p className="font-mono text-xs font-bold text-ink-primary">{order.id}</p>
                  <p className="text-xs text-ink-secondary">
                    {order.studentName} • {order.pantryName}
                  </p>
                  <p className="text-[11px] text-ink-muted">
                    {formatDateTime(order.createdAt)}
                  </p>
                </div>
                <div className="text-right">
                  <p className="text-sm font-extrabold text-ink-primary">
                    {formatINR(order.totalAmount)}
                  </p>
                  <Badge
                    variant={orderStatusBadge(order).variant}
                  >
                    {orderStatusBadge(order).label}
                  </Badge>
                </div>
              </div>
            ))}
          </div>}
        </Card>
      </div>
    </div>
  );
};
