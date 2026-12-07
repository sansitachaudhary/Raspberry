import React from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight, CheckCircle2, Clock, QrCode, ReceiptText, XCircle } from 'lucide-react';
import { useAppStore } from '@/store/useAppStore';
import { orderStatusBadge } from '@/utils/orderStatus';
import { Badge } from '@/components/common/Badge';
import { Button } from '@/components/common/Button';
import { Card } from '@/components/common/Card';
import { EmptyState } from '@/components/common/EmptyState';
import { formatDateTime, formatINR } from '@/utils/format';

export const OrderHistoryPage: React.FC = () => {
  const navigate = useNavigate();
  const orders = useAppStore((s) => s.orders);
  const currentStudentId = useAppStore((s) => s.currentStudentId);

  const studentOrders = orders.filter((o) => o.studentId === currentStudentId);

  if (studentOrders.length === 0) {
    return (
      <EmptyState
        icon={<ReceiptText className="h-7 w-7" />}
        title="No Campus Pantry Orders Yet"
        description="Once you complete a purchase at a hostel pantry, your digital QR receipt will appear here."
        actionLabel="Explore Campus Pantry"
        onAction={() => navigate('/student/pantry')}
      />
    );
  }

  return (
    <div className="mx-auto max-w-4xl space-y-5">
      <div>
        <h1 className="text-2xl font-extrabold text-ink-primary">Your Orders & Receipts</h1>
        <p className="text-sm text-ink-secondary">
          Tap any order to open its digital QR receipt for pantry counter collection.
        </p>
      </div>

      <div className="space-y-3.5">
        {studentOrders.map((order) => {
          const collected = order.collectionStatus === 'collected';
          const cancelled = order.collectionStatus === 'cancelled';
          const status = orderStatusBadge(order);
          return (
            <Card key={order.id} hover className="p-5">
              <div className="flex flex-col justify-between gap-4 sm:flex-row sm:items-center">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs font-extrabold text-ink-primary">
                      {order.id}
                    </span>
                    <Badge variant={status.variant}>
                      {cancelled ? <XCircle className="h-3 w-3" /> : collected ? <CheckCircle2 className="h-3 w-3" /> : <Clock className="h-3 w-3" />}
                      {status.label}
                    </Badge>
                    <Badge variant="neutral">{order.receiptCode}</Badge>
                  </div>
                  <p className="text-sm font-bold text-ink-primary">{order.pantryName}</p>
                  <p className="text-xs text-ink-muted">
                    {order.items.map((i) => `${i.quantity}× ${i.name}`).join(', ')}
                  </p>
                  <p className="text-[11px] text-ink-muted">
                    Ordered {formatDateTime(order.createdAt)} •{' '}
                    {order.paymentStatus === 'paid' ? `Paid via ${order.paymentMethod.toUpperCase()}` : 'Not paid'}
                  </p>
                </div>

                <div className="flex items-center justify-between gap-4 sm:flex-col sm:items-end">
                  <div className="text-left sm:text-right">
                    <p className="text-lg font-extrabold text-ink-primary">
                      {formatINR(order.totalAmount)}
                    </p>
                    <p className="text-[11px] font-semibold text-status-success">
                      ₹0 delivery fee
                    </p>
                  </div>
                  <Button
                    size="sm"
                    variant={collected ? 'outline' : 'primary'}
                    onClick={() => navigate(`/student/orders/${order.id}`)}
                    leftIcon={<QrCode className="h-3.5 w-3.5" />}
                    rightIcon={<ArrowRight className="h-3.5 w-3.5" />}
                  >
                    View Receipt
                  </Button>
                </div>
              </div>
            </Card>
          );
        })}
      </div>
    </div>
  );
};
