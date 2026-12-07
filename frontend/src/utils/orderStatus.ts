import type { BadgeVariant } from '@/components/common/Badge';
import { Order } from '@/types';

/** One label for an order's state, so every screen describes it the same way. */
export function orderStatusBadge(order: Order): { label: string; variant: BadgeVariant } {
  if (order.collectionStatus === 'cancelled') return { label: 'Cancelled', variant: 'danger' };
  if (order.collectionStatus === 'collected') return { label: 'Collected', variant: 'success' };
  if (order.paymentStatus === 'failed') return { label: 'Payment failed', variant: 'danger' };
  if (order.paymentStatus !== 'paid') return { label: 'Awaiting payment', variant: 'warning' };
  if (order.collectionStatus === 'preparing') return { label: 'Being packed', variant: 'info' };
  return { label: 'Ready for collection', variant: 'orange' };
}

/** Paid and not yet handed over: still in the pantry's queue. */
export function isAwaitingPickup(order: Order): boolean {
  return (
    order.paymentStatus === 'paid' &&
    (order.collectionStatus === 'ready_for_collection' || order.collectionStatus === 'preparing')
  );
}
