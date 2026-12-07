import React, { useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { Html5Qrcode } from 'html5-qrcode';
import {
  AlertCircle,
  Camera,
  CameraOff,
  CheckCircle2,
  Keyboard,
  QrCode,
  ShieldAlert,
} from 'lucide-react';
import { orderService } from '@/services/orderService';
import { isApiMode } from '@/services/apiClient';
import { useAppStore } from '@/store/useAppStore';
import { Order } from '@/types';
import { Badge } from '@/components/common/Badge';
import { Button } from '@/components/common/Button';
import { Card } from '@/components/common/Card';
import { Input } from '@/components/common/Input';
import { ReceiptVerificationCard } from '@/components/pantry/ReceiptVerificationCard';

export const AttendantScanPage: React.FC = () => {
  const location = useLocation();
  const prefillCode = (location.state as { prefillCode?: string } | null)?.prefillCode;

  const orders = useAppStore((s) => s.orders);
  const pantries = useAppStore((s) => s.pantries);
  const attendantAccount = useAppStore((s) => s.attendantAccount);
  const confirmOrderCollection = useAppStore((s) => s.confirmOrderCollection);
  const activeRole = useAppStore((s) => s.activeRole);
  const lookupReceipt = useAppStore((s) => s.lookupReceipt);
  const markOrderReady = useAppStore((s) => s.markOrderReady);
  const confirmPickup = useAppStore((s) => s.confirmPickup);
  const apiMode = isApiMode();
  const isAdminCounter = activeRole === 'admin' || activeRole === 'pantry_manager';

  const activePantryId = attendantAccount?.assignedPantryId || pantries[0]?.id;
  const activePantry = pantries.find((p) => p.id === activePantryId);
  // Attendants work one counter; admins and pantry managers can hand over at any pantry.
  const counterPantryId = isAdminCounter ? undefined : activePantryId;
  const [scannedCode, setScannedCode] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const [manualCode, setManualCode] = useState(prefillCode || '');
  const [verifiedOrder, setVerifiedOrder] = useState<Order | null>(null);
  const [rejectedOrder, setRejectedOrder] = useState<Order | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [successBanner, setSuccessBanner] = useState<string | null>(null);
  const [cameraActive, setCameraActive] = useState(false);
  const [cameraStarting, setCameraStarting] = useState(false);
  const [cameraHint, setCameraHint] = useState<string | null>(null);

  const scannerRef = useRef<Html5Qrcode | null>(null);
  const scanInProgressRef = useRef(false);
  const regionId = 'attendant-receipt-qr-reader';

  const stopCamera = async (updateUi = true) => {
    const scanner = scannerRef.current;
    scannerRef.current = null;
    if (scanner) {
      try { await scanner.stop(); } catch { /* Scanner may not have started. */ }
      try { scanner.clear(); } catch { /* The reader can already be detached. */ }
    }
    if (updateUi) setCameraActive(false);
  };

  useEffect(() => {
    return () => {
      void stopCamera(false);
    };
  }, []);

  const verifyCodeWithServer = async (rawInput: string): Promise<boolean> => {
    const code = rawInput.trim();
    if (!code) return false;
    setBusy(true);
    const res = await lookupReceipt(code, counterPantryId);
    setBusy(false);
    if (!res.success || !res.order) {
      setErrorMessage(res.message || 'Receipt verification failed.');
      return false;
    }
    setScannedCode(code);
    const order = res.order;
    if (order.collectionStatus === 'collected' || order.collectionStatus === 'cancelled' || order.paymentStatus !== 'paid') {
      setErrorMessage(
        order.collectionStatus === 'collected'
          ? `${order.receiptCode} was already collected. Do not hand over items again.`
          : 'This order is not cleared for collection.'
      );
      setRejectedOrder(order);
      return false;
    }
    setVerifiedOrder(order);
    return true;
  };

  const verifyCode = (rawInput: string): boolean | Promise<boolean> => {
    setErrorMessage(null);
    setSuccessBanner(null);
    setVerifiedOrder(null);
    setRejectedOrder(null);
    if (apiMode) return verifyCodeWithServer(rawInput);

    const res = orderService.verifyReceiptForAttendant(
      rawInput,
      orders,
      activePantryId
    );
    if (!res.success || !res.data) {
      setErrorMessage(res.message || 'Receipt verification failed.');
      setRejectedOrder(res.data || null);
      return false;
    }
    setRejectedOrder(null);
    setVerifiedOrder(res.data);
    return true;
  };

  useEffect(() => {
    if (prefillCode) {
      void verifyCode(prefillCode);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [prefillCode]);

  const startCamera = async () => {
    if (scannerRef.current) return;
    scanInProgressRef.current = false;
    setCameraStarting(true);
    setCameraHint('Starting camera...');
    try {
      const qr = new Html5Qrcode(regionId);
      scannerRef.current = qr;
      await qr.start(
        { facingMode: 'environment' },
        { fps: 10, qrbox: { width: 230, height: 230 } },
        (decoded) => {
          if (scanInProgressRef.current) return;
          scanInProgressRef.current = true;
          void Promise.resolve(verifyCode(decoded)).then((ok) => {
            if (ok) void stopCamera();
            else scanInProgressRef.current = false;
          });
        },
        () => {}
      );
      setCameraActive(true);
      setCameraStarting(false);
      setCameraHint(null);
    } catch {
      await stopCamera(false);
      setCameraActive(false);
      setCameraStarting(false);
      setCameraHint(
        'Camera unavailable or permission denied. Enter the receipt code manually or pick a demo order below.'
      );
    }
  };

  const handleMarkReady = async (orderId: string) => {
    setBusy(true);
    const ok = await markOrderReady(orderId);
    setBusy(false);
    if (ok && scannedCode) {
      // Reload the card so it shows the order as ready.
      const res = await lookupReceipt(scannedCode, counterPantryId);
      if (res.success && res.order) setVerifiedOrder(res.order);
      setSuccessBanner(`Order ${orderId} is ready. You can hand it over now.`);
    } else if (!ok) {
      setErrorMessage(useAppStore.getState().apiStatus.error || 'Could not mark the order ready.');
    }
  };

  const handleConfirmHandover = async (orderId: string) => {
    if (apiMode) {
      if (!scannedCode) return;
      setBusy(true);
      const res = await confirmPickup(scannedCode, counterPantryId);
      setBusy(false);
      if (!res.success) {
        setErrorMessage(res.message);
        return;
      }
      setErrorMessage(null);
      setSuccessBanner(res.message);
      if (res.order) setVerifiedOrder(res.order);
      return;
    }
    const res = confirmOrderCollection(orderId);
    if (!res.success) {
      setErrorMessage(res.message);
      return;
    }
    setSuccessBanner(res.message);
    if (res.order) {
      setVerifiedOrder(res.order);
    }
  };

  const pantryOrders = orders.filter((o) => o.pantryId === activePantryId);

  return (
    <div className="mx-auto max-w-6xl space-y-5 sm:space-y-6">
      <div>
        <h1 className="text-2xl font-extrabold text-ink-primary">
          Verify Customer Receipt QR
        </h1>
        <p className="text-sm text-ink-secondary">
          Counter: <strong>{isAdminCounter ? 'Any pantry' : activePantry?.name}</strong> • Single-use QR validation prevents duplicate claims.
        </p>
      </div>

      {errorMessage && (
        <div role="alert" className="flex items-start gap-2.5 rounded-2xl border border-red-200 bg-status-danger-bg p-4 text-sm font-semibold text-status-danger">
          <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0" />
          <span>{errorMessage}</span>
        </div>
      )}

      {successBanner && (
        <div role="status" aria-live="polite" className="flex items-center gap-2.5 rounded-2xl border border-green-200 bg-status-success-bg p-4 text-sm font-bold text-status-success">
          <CheckCircle2 className="h-5 w-5 shrink-0" />
          <span>{successBanner}</span>
        </div>
      )}

      {rejectedOrder && (
        <Card className="border-l-4 border-l-status-danger p-4 sm:p-5" aria-live="polite">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 className="text-base font-bold text-ink-primary">Order details — not cleared for collection</h2>
              <p className="mt-1 text-sm text-ink-secondary">{rejectedOrder.studentName} · {rejectedOrder.studentEmail}</p>
              <p className="mt-1 font-mono text-xs text-ink-muted">{rejectedOrder.id} · {rejectedOrder.receiptCode}</p>
            </div>
            <Badge variant={rejectedOrder.collectionStatus === 'cancelled' || rejectedOrder.paymentStatus !== 'paid' ? 'danger' : 'neutral'}>
              {rejectedOrder.collectionStatus === 'cancelled' ? 'Cancelled' : rejectedOrder.collectionStatus === 'collected' ? 'Already collected' : rejectedOrder.paymentStatus !== 'paid' ? 'Payment unsettled' : 'Verification failed'}
            </Badge>
          </div>
          <ul className="mt-4 divide-y divide-surface-border border-y border-surface-border">
            {rejectedOrder.items.map((item) => (
              <li key={item.productId} className="flex justify-between gap-3 py-2.5 text-sm">
                <span className="text-ink-primary">{item.name}</span>
                <span className="shrink-0 font-semibold text-ink-secondary">Qty {item.quantity}</span>
              </li>
            ))}
          </ul>
          <p className="mt-3 text-xs text-ink-muted">Do not hand over items. Follow the status and ask the student to contact pantry support if needed.</p>
        </Card>
      )}

      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left: Scanner + Manual + Demo Triggers */}
        <div className="space-y-5 lg:col-span-5">
          <Card className="min-w-0 p-4 sm:p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Camera className="h-5 w-5 text-brand-orange-hover" />
                <h2 className="text-base font-bold text-ink-primary">QR Camera</h2>
              </div>
              {cameraActive ? (
                <Button size="sm" variant="outline" onClick={() => void stopCamera()} leftIcon={<CameraOff className="h-4 w-4" />}>
                  Stop
                </Button>
              ) : (
                <Button size="sm" onClick={startCamera} isLoading={cameraStarting} disabled={cameraStarting} leftIcon={<Camera className="h-4 w-4" />}>
                  {cameraStarting ? 'Starting camera' : 'Start Camera'}
                </Button>
              )}
            </div>

            <div className="overflow-hidden rounded-2xl border border-dashed border-surface-border bg-surface-subtle">
              <div id={regionId} className="min-h-[200px] w-full [&_video]:max-h-[55dvh] [&_video]:object-cover" />
              {!cameraActive && (
                <div className="flex flex-col items-center px-4 pb-6 text-center">
                  <QrCode className="h-8 w-8 text-ink-muted" />
                  <p role={cameraHint ? 'status' : undefined} className="mt-2 max-w-sm text-sm text-ink-secondary">
                    {cameraHint || 'Allow camera access when prompted, then point the camera at the QR code on the student’s receipt. You can enter the code manually if camera access is unavailable.'}
                  </p>
                </div>
              )}
            </div>

            <form
              onSubmit={(e) => {
                e.preventDefault();
                void verifyCode(manualCode);
              }}
              className="space-y-3 border-t border-surface-border pt-4"
            >
              <Input
                label="Manual Receipt / Order Code"
                placeholder={apiMode ? 'Paste the receipt QR text (SCP-RECEIPT:…)' : 'e.g. RCPT-8421 or ORD-2612-8421'}
                value={manualCode}
                onChange={(e) => setManualCode(e.target.value)}
                leftIcon={<Keyboard className="h-4 w-4" />}
              />
              <Button type="submit" variant="secondary" className="w-full" isLoading={busy && !verifiedOrder}>
                Verify Receipt Code
              </Button>
            </form>
          </Card>

          <Card className="min-w-0 p-4 sm:p-5 space-y-3">
            <p className="text-xs font-bold uppercase tracking-wider text-brand-orange-hover">
              Demo Receipt Test Cases
            </p>
            <div className="space-y-2">
              {apiMode && (
                <p className="text-xs text-ink-muted">
                  Live receipts are checked on the server, so scan the student’s QR. Receipt numbers alone are not accepted.
                </p>
              )}
              {!apiMode && pantryOrders.slice(0, 4).map((o) => (
                <button
                  key={o.id}
                  type="button"
                  onClick={() => {
                    setManualCode(o.receiptCode);
                    void verifyCode(o.qrPayload);
                  }}
                  className="flex w-full items-center justify-between rounded-xl border border-surface-border bg-surface-canvas px-3.5 py-2.5 text-left transition hover:border-brand-orange"
                >
                  <div>
                    <p className="font-mono text-xs font-bold text-ink-primary">
                      {o.receiptCode} • {o.studentName}
                    </p>
                    <p className="text-[11px] text-ink-muted">
                      {o.items.length} line item(s)
                    </p>
                  </div>
                  <Badge variant={o.collectionStatus === 'cancelled' ? 'danger' : o.collectionStatus === 'collected' ? 'neutral' : o.paymentStatus !== 'paid' ? 'warning' : 'orange'}>
                    {o.collectionStatus === 'cancelled' ? 'Cancelled' : o.collectionStatus === 'collected' ? 'Already Collected' : o.paymentStatus !== 'paid' ? 'Payment Unsettled' : 'Ready'}
                  </Badge>
                </button>
              ))}
              <button
                type="button"
                onClick={() => {
                  setManualCode('RCPT-FAKE-999');
                  void verifyCode('RCPT-FAKE-999');
                }}
                className="flex w-full items-center justify-between rounded-xl border border-red-200 bg-status-danger-bg/50 px-3.5 py-2.5 text-left text-xs font-semibold text-status-danger"
              >
                <span>Test Invalid / Forged Receipt (RCPT-FAKE-999)</span>
                <AlertCircle className="h-4 w-4" />
              </button>
            </div>
          </Card>
        </div>

        {/* Right: Verification Result */}
        <div className="min-w-0 lg:col-span-7">
          {verifiedOrder ? (
            <ReceiptVerificationCard
              order={verifiedOrder}
              onConfirmHandover={(id) => void handleConfirmHandover(id)}
              onMarkReady={apiMode ? (id) => void handleMarkReady(id) : undefined}
              busy={busy}
            />
          ) : (
            <Card className="flex h-full min-h-[320px] flex-col items-center justify-center p-8 text-center">
              <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-brand-orange-light text-brand-orange-hover">
                <QrCode className="h-7 w-7" />
              </div>
              <h3 className="mt-4 text-base font-bold text-ink-primary">
                Awaiting Receipt Scan
              </h3>
              <p className="mt-1 max-w-sm text-xs text-ink-muted">
                {apiMode
                  ? 'Scan a student’s digital receipt QR, or paste its text, to inspect purchased items and confirm handover.'
                  : 'Scan a student’s digital receipt QR or pick one of the demo receipts on the left to inspect purchased items and confirm handover.'}
              </p>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
};
