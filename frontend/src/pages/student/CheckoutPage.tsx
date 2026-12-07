import React, { useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  AlertCircle,
  CheckCircle2,
  CreditCard,
  Landmark,
  MapPin,
  ShieldCheck,
  Smartphone,
  Wallet,
  XCircle,
} from 'lucide-react';
import { PaymentMethod } from '@/types';
import { orderService } from '@/services/orderService';
import { isApiMode } from '@/services/apiClient';
import { useAppStore } from '@/store/useAppStore';
import { Badge } from '@/components/common/Badge';
import { Button } from '@/components/common/Button';
import { Card } from '@/components/common/Card';
import { EmptyState } from '@/components/common/EmptyState';
import { formatINR } from '@/utils/format';

const PAYMENT_OPTIONS: {
  id: PaymentMethod;
  title: string;
  subtitle: string;
  icon: React.ReactNode;
}[] = [
  {
    id: 'upi',
    title: 'UPI (GPay / PhonePe / Paytm)',
    subtitle: 'Instant simulated UPI intent',
    icon: <Smartphone className="h-5 w-5 text-brand-orange-hover" />,
  },
  {
    id: 'swiggy_pay',
    title: 'Swiggy Pay Campus Wallet',
    subtitle: 'Simulated 1-tap campus balance',
    icon: <Wallet className="h-5 w-5 text-brand-orange-hover" />,
  },
  {
    id: 'card',
    title: 'Debit / Credit Card',
    subtitle: 'Simulated Visa / RuPay / Mastercard',
    icon: <CreditCard className="h-5 w-5 text-brand-orange-hover" />,
  },
  {
    id: 'netbanking',
    title: 'NetBanking',
    subtitle: 'Simulated campus partner banks',
    icon: <Landmark className="h-5 w-5 text-brand-orange-hover" />,
  },
];

export const CheckoutPage: React.FC = () => {
  const navigate = useNavigate();
  const cart = useAppStore((s) => s.cart);
  const products = useAppStore((s) => s.products);
  const pantries = useAppStore((s) => s.pantries);
  const offers = useAppStore((s) => s.offers);
  const appliedPromoCode = useAppStore((s) => s.appliedPromoCode);
  const placeSimulatedOrder = useAppStore((s) => s.placeSimulatedOrder);
  const placeApiOrder = useAppStore((s) => s.placeApiOrder);

  const [paymentMethod, setPaymentMethod] = useState<PaymentMethod>('upi');
  const [isProcessing, setIsProcessing] = useState(false);
  const [paymentError, setPaymentError] = useState<string | null>(null);
  const [failedTxId, setFailedTxId] = useState<string | null>(null);
  const paymentInFlight = useRef(false);
  const idempotencyKey = useRef(`checkout-${Date.now()}-${Math.random().toString(36).slice(2)}`);

  const pantryId = cart[0]?.pantryId;
  const pantry = pantries.find((p) => p.id === pantryId);

  const totals = useMemo(
    () => orderService.calculateCartTotals(cart, products, offers, appliedPromoCode),
    [cart, products, offers, appliedPromoCode]
  );

  if (cart.length === 0 || !pantry) {
    return (
      <EmptyState
        title="Nothing to Checkout"
        description="Add items from your campus pantry before proceeding to payment."
        actionLabel="Browse Pantry"
        onAction={() => navigate('/student/pantry')}
      />
    );
  }

  const handleSimulatedPayment = (simulateSuccess: boolean) => {
    if (paymentInFlight.current) return;
    paymentInFlight.current = true;
    setPaymentError(null);
    setFailedTxId(null);
    setIsProcessing(true);

    if (isApiMode()) {
      // The server places the order (reserving stock), then the demo payment settles it.
      void placeApiOrder({ paymentMethod, simulateSuccess, idempotencyKey: idempotencyKey.current }).then((result) => {
        setIsProcessing(false);
        paymentInFlight.current = false;
        if (!result.success || !result.order) {
          setPaymentError(result.message);
          setFailedTxId(result.transactionId || null);
          return;
        }
        navigate(`/student/orders/${result.order.id}`, { state: { justPaid: true } });
      });
      return;
    }

    setTimeout(() => {
      const result = placeSimulatedOrder({ paymentMethod, simulateSuccess, idempotencyKey: idempotencyKey.current });
      setIsProcessing(false);
      paymentInFlight.current = false;

      if (!result.success || !result.order) {
        setPaymentError(result.message);
        setFailedTxId(result.transactionId);
        return;
      }

      navigate(`/student/orders/${result.order.id}`, {
        state: { justPaid: true },
      });
    }, 900);
  };

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div>
        <Badge variant="info">Simulated Digital Payment Gateway</Badge>
        <h1 className="mt-2 text-2xl font-extrabold text-ink-primary">Checkout & Payment</h1>
        <p className="text-sm text-ink-secondary">
          Review your counter pickup details and complete simulated digital payment.
        </p>
      </div>

      {paymentError && (
        <div role="alert" className="rounded-2xl border border-red-200 bg-status-danger-bg p-4 text-status-danger">
          <div className="flex items-start gap-2.5">
            <XCircle className="mt-0.5 h-5 w-5 shrink-0" />
            <div>
              <p className="text-sm font-bold">Payment Failed{failedTxId ? ` (${failedTxId})` : ''}</p>
              <p className="mt-0.5 text-xs">{paymentError}</p>
            </div>
          </div>
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left: Pantry + Payment Method */}
        <div className="space-y-5 lg:col-span-7">
          <Card className="p-5">
            <h2 className="text-sm font-bold uppercase tracking-wider text-ink-muted">
              Collection Pantry
            </h2>
            <div className="mt-3 flex items-start justify-between gap-4">
              <div>
                <p className="text-base font-extrabold text-ink-primary">{pantry.name}</p>
                <p className="mt-1 flex items-center gap-1.5 text-xs text-ink-secondary">
                  <MapPin className="h-3.5 w-3.5 text-brand-orange-hover" />
                  {pantry.location}
                </p>
                <p className="mt-1 text-xs text-ink-muted">
                  Hours: {pantry.operatingHours} • Attendant: {pantry.attendantName}
                </p>
              </div>
              <Badge variant="success">₹0 Delivery Fee</Badge>
            </div>
          </Card>

          <Card className="p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-base font-extrabold text-ink-primary">
                Select Simulated Payment Method
              </h2>
              <ShieldCheck className="h-5 w-5 text-status-success" />
            </div>

            <div className="space-y-2.5">
              {PAYMENT_OPTIONS.map((opt) => {
                const selected = paymentMethod === opt.id;
                return (
                  <button
                    key={opt.id}
                    type="button"
                    aria-pressed={selected}
                    disabled={isProcessing}
                    onClick={() => setPaymentMethod(opt.id)}
                    className={`flex w-full items-center justify-between rounded-2xl border p-4 text-left transition ${
                      selected
                        ? 'border-brand-orange bg-brand-orange-light/50 ring-2 ring-brand-orange/20'
                        : 'border-surface-border bg-white hover:bg-surface-subtle'
                    }`}
                  >
                    <div className="flex items-center gap-3">
                      <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-white border border-surface-border">
                        {opt.icon}
                      </div>
                      <div>
                        <p className="text-sm font-bold text-ink-primary">{opt.title}</p>
                        <p className="text-xs text-ink-muted">{opt.subtitle}</p>
                      </div>
                    </div>
                    <span
                      className={`h-5 w-5 rounded-full border-2 flex items-center justify-center ${
                        selected ? 'border-brand-orange' : 'border-surface-border'
                      }`}
                    >
                      {selected && <span className="h-2.5 w-2.5 rounded-full bg-brand-orange" />}
                    </span>
                  </button>
                );
              })}
            </div>

            <div className="rounded-xl bg-surface-subtle p-3 text-xs text-ink-secondary flex items-start gap-2">
              <AlertCircle className="h-4 w-4 shrink-0 text-brand-orange-hover mt-0.5" />
              <span>
                No real money is charged. Use <strong>Confirm & Pay</strong> to generate a live QR receipt and deduct pantry stock, or <strong>Simulate Failed Payment</strong> to verify stock remains untouched.
              </span>
            </div>
          </Card>
        </div>

        {/* Right: Order Summary & Pay CTAs */}
        <div className="lg:col-span-5">
          <Card className="p-5 space-y-4">
            <h2 className="text-base font-extrabold text-ink-primary">Order Summary</h2>

            <div className="max-h-56 space-y-2.5 overflow-y-auto pr-1 scrollbar-thin">
              {totals.items.map((item) => (
                <div key={item.productId} className="flex justify-between text-xs">
                  <span className="font-medium text-ink-primary">
                    {item.quantity} × {item.name}
                  </span>
                  <span className="font-bold text-ink-primary">
                    {formatINR(item.lineTotal)}
                  </span>
                </div>
              ))}
            </div>

            <div className="space-y-2 border-t border-surface-border pt-3 text-xs">
              <div className="flex justify-between text-ink-secondary">
                <span>Item Total (after offers)</span>
                <span>{formatINR(totals.subtotalSelling - totals.promoDiscount)}</span>
              </div>
              <div className="flex justify-between text-ink-secondary">
                <span>Taxes (GST)</span>
                <span>{formatINR(totals.taxAmount)}</span>
              </div>
              <div className="flex justify-between font-semibold text-status-success">
                <span>Delivery Fee</span>
                <span>₹0</span>
              </div>
              <div className="flex justify-between border-t border-surface-border pt-2.5 text-base font-extrabold text-ink-primary">
                <span>Payable Now</span>
                <span>{formatINR(totals.totalAmount)}</span>
              </div>
            </div>

            <div className="space-y-2.5 pt-2">
              <Button
                size="lg"
                className="w-full"
                isLoading={isProcessing}
                onClick={() => handleSimulatedPayment(true)}
                leftIcon={<CheckCircle2 className="h-4 w-4" />}
              >
                Confirm & Pay {formatINR(totals.totalAmount)}
              </Button>
              <Button
                size="sm"
                variant="outline"
                className="w-full text-status-danger border-red-200 hover:bg-status-danger-bg"
                disabled={isProcessing}
                onClick={() => handleSimulatedPayment(false)}
              >
                Simulate Failed Payment (Demo)
              </Button>
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
};
