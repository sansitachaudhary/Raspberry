import React, { useState } from 'react';
import { CheckCircle2, Clock, PackageCheck, ShieldAlert, UserCheck, X } from 'lucide-react';
import { Order } from '@/types';
import { Badge } from '@/components/common/Badge';
import { Button } from '@/components/common/Button';
import { Card } from '@/components/common/Card';
import { formatDateTime, formatINR } from '@/utils/format';

interface ReceiptVerificationCardProps {
  order: Order;
  onConfirmHandover: (orderId: string) => void;
  /** API mode: paid orders must be marked ready before they can be handed over. */
  onMarkReady?: (orderId: string) => void;
  busy?: boolean;
}

export const ReceiptVerificationCard: React.FC<ReceiptVerificationCardProps> = ({
  order,
  onConfirmHandover,
  onMarkReady,
  busy = false,
}) => {
  const isCollected = order.collectionStatus === 'collected';
  const isCancelled = order.collectionStatus === 'cancelled';
  const isUnpaid = order.paymentStatus !== 'paid';
  const isPreparing = order.collectionStatus === 'preparing';
  const canCollect = !isCollected && !isCancelled && !isUnpaid && !isPreparing;
  const [confirming, setConfirming] = useState(false);

  return (
    <Card className={`min-w-0 border-2 p-4 sm:p-6 space-y-5 ${canCollect ? 'border-status-success/40' : 'border-status-danger/30'}`}>
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-surface-border pb-4">
        <div>
          <div className="flex items-center gap-2">
            <Badge variant={isCancelled || isUnpaid ? 'danger' : isCollected ? 'neutral' : isPreparing ? 'info' : 'success'}>
              {isCancelled ? 'Cancelled' : isUnpaid ? 'Payment Unsettled' : isCollected ? 'Already Collected' : isPreparing ? 'Paid · Being Packed' : 'Valid & Ready for Handover'}
            </Badge>
            <span className="font-mono text-xs font-bold text-ink-muted">
              {order.receiptCode}
            </span>
          </div>
          <h3 className="mt-2 text-lg font-extrabold text-ink-primary">{order.id}</h3>
          <p className="mt-0.5 flex items-start gap-1.5 break-words text-xs text-ink-secondary">
            <UserCheck className="h-3.5 w-3.5 text-brand-orange-hover" />
            <span>
              {order.studentName} ({order.studentEmail}) • Paid {formatINR(order.totalAmount)}
            </span>
          </p>
          <p className="mt-0.5 break-words text-[11px] text-ink-muted">
            Ordered {formatDateTime(order.createdAt)} • TXN {order.transactionId}
          </p>
        </div>
      </div>

      <div>
        <h4 className="mb-2.5 text-xs font-bold uppercase tracking-wider text-ink-muted">
          Items to Hand Over ({order.items.reduce((s, i) => s + i.quantity, 0)} units)
        </h4>
        <div className="space-y-2">
          {order.items.map((item) => (
            <div
              key={item.productId}
              className="flex min-w-0 items-center justify-between gap-2 rounded-xl border border-surface-border bg-surface-canvas px-3 py-2.5 sm:px-4"
            >
              <div className="flex min-w-0 items-center gap-2 sm:gap-3">
                <img
                  src={item.imageUrl}
                  alt={item.name}
                  className="h-10 w-10 rounded-lg bg-white object-contain p-0.5"
                />
                <div className="min-w-0">
                  <p className="break-words text-sm font-bold text-ink-primary">{item.name}</p>
                  <p className="text-xs text-ink-muted">{item.unit}</p>
                </div>
              </div>
              <span className="rounded-xl bg-brand-orange-light px-3 py-1 text-sm font-extrabold text-brand-orange-hover">
                Qty: {item.quantity}
              </span>
            </div>
          ))}
        </div>
      </div>

      {isPreparing && !isUnpaid && !isCancelled ? (
        <div className="space-y-3 rounded-2xl border border-blue-200 bg-status-info-bg p-4">
          <p className="flex items-center gap-2 text-sm font-bold text-ink-primary">
            <Clock className="h-4 w-4 text-status-info" /> Not marked ready yet
          </p>
          <p className="text-xs text-ink-secondary">
            Pack these items, then mark the order ready. Handover is allowed once it is ready.
          </p>
          {onMarkReady && (
            <Button size="lg" className="w-full" isLoading={busy} disabled={busy} leftIcon={<PackageCheck className="h-5 w-5" />} onClick={() => onMarkReady(order.id)}>
              Mark Ready for Pickup
            </Button>
          )}
        </div>
      ) : !canCollect ? (
        <div className="flex items-center gap-2 rounded-xl bg-surface-subtle p-3.5 text-xs font-semibold text-ink-secondary">
          {isCollected ? <CheckCircle2 className="h-4 w-4 text-status-success" /> : <ShieldAlert className="h-4 w-4 text-status-danger" />}
          <span>
            {isCollected
              ? `Handed over on ${formatDateTime(order.collectedAt || order.createdAt)} by ${order.collectedBy || 'Attendant'}.`
              : isCancelled
                ? 'This order was cancelled. Do not hand over items.'
                : 'Payment is not settled. Do not hand over items.'}
          </span>
        </div>
      ) : confirming ? (
        <div className="space-y-3 rounded-2xl border border-amber-200 bg-status-warning-bg p-4">
          <p className="text-sm font-bold text-ink-primary">Confirm handover to {order.studentName}?</p>
          <p className="text-xs text-ink-secondary">This marks the receipt as collected and stops it from being used again.</p>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            <Button size="lg" variant="success" className="w-full" isLoading={busy} disabled={busy} leftIcon={<PackageCheck className="h-5 w-5" />} onClick={() => { setConfirming(false); onConfirmHandover(order.id); }}>
              Confirm Collection
            </Button>
            <Button size="lg" variant="outline" className="w-full" leftIcon={<X className="h-4 w-4" />} onClick={() => setConfirming(false)}>
              Cancel
            </Button>
          </div>
        </div>
      ) : (
        <Button
          size="lg"
          variant="success"
          className="w-full"
          leftIcon={<PackageCheck className="h-5 w-5" />}
          onClick={() => setConfirming(true)}
        >
          Review & Confirm Collection
        </Button>
      )}
    </Card>
  );
};
