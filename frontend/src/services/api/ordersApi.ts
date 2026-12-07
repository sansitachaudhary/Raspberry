/**
 * Orders, receipts, the pantry order queue and pickup (API mode).
 * Maps the server's order view into the frontend's existing Order type.
 */
import { api, apiRequest } from '@/services/apiClient';
import { money, toApiId, toCategory, toId } from '@/services/api/backend2Api';
import { CollectionStatus, Order, PaymentMethod, PaymentStatus, Product } from '@/types';
import { createProductArt } from '@/utils/productArt';

interface PageDto<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

interface OrderLineDto {
  product_id: number;
  product_name: string;
  quantity: number;
  unit_price: string;
  subtotal: string;
}

export interface OrderViewDto {
  order_id: number;
  status: string; // pending | confirmed | ready | collected | expired | cancelled
  pantry_id: number;
  pantry_name: string;
  pantry_location: string | null;
  student_name: string;
  enrollment_number: string;
  receipt_number: string | null;
  subtotal: string;
  discount_amount: string;
  tax_amount: string;
  total_amount: string;
  item_count: number;
  payment_status: string; // paid | pending | failed | refunded | unpaid
  payment_method: string | null;
  transaction_id: string | null;
  created_at: string | null;
  reservation_expires_at: string | null;
  ready_at: string | null;
  collected_at: string | null;
  collected_by: number | null;
  collected_by_name: string | null;
  items: OrderLineDto[];
}

interface ReceiptDto {
  receipt_number: string;
  order_id: number;
  redemption_status: string;
  qr_payload: string | null;
}

interface PaymentDto {
  payment_id: number;
  status: 'pending' | 'success' | 'failed' | 'refunded';
  transaction_id: string | null;
  failure_reason: string | null;
}

interface DemoPaymentDto {
  payment: PaymentDto;
  order: OrderViewDto;
}

const SERVER_METHOD: Record<PaymentMethod, string> = {
  upi: 'upi',
  card: 'card',
  swiggy_pay: 'wallet',
  netbanking: 'net_banking',
};

const FRONTEND_METHOD: Record<string, PaymentMethod> = {
  upi: 'upi',
  card: 'card',
  wallet: 'swiggy_pay',
  net_banking: 'netbanking',
};

function toCollectionStatus(status: string): CollectionStatus {
  if (status === 'ready') return 'ready_for_collection';
  if (status === 'collected') return 'collected';
  if (status === 'expired' || status === 'cancelled') return 'cancelled';
  return 'preparing'; // pending (awaiting payment) and confirmed (paid, being packed)
}

function toPaymentStatus(status: string): PaymentStatus {
  if (status === 'paid') return 'paid';
  if (status === 'failed') return 'failed';
  return 'pending';
}

/** `products` (when known) supplies item pictures; otherwise artwork is generated. */
export function toOrder(dto: OrderViewDto, products: Product[] = [], extra: Partial<Order> = {}): Order {
  const subtotal = money(dto.subtotal);
  return {
    id: toId(dto.order_id),
    receiptCode: dto.receipt_number ?? 'Awaiting payment',
    qrPayload: '', // only the receipt endpoint gives the owner their QR
    studentId: '',
    studentName: dto.student_name,
    studentEmail: dto.enrollment_number,
    universityId: '',
    pantryId: toId(dto.pantry_id),
    pantryName: dto.pantry_name,
    pantryLocation: dto.pantry_location ?? '',
    items: dto.items.map((line) => {
      const product = products.find((p) => p.id === toId(line.product_id));
      const unitPrice = money(line.unit_price);
      return {
        productId: toId(line.product_id),
        name: line.product_name,
        unit: product?.unit ?? '1 unit',
        quantity: line.quantity,
        mrp: unitPrice,
        unitPrice,
        taxRatePercent: 0,
        lineTotal: money(line.subtotal),
        imageUrl:
          product?.imageUrl ??
          createProductArt(line.product_name, `₹${unitPrice}`, toCategory(product?.category ?? '')),
      };
    }),
    subtotalMrp: subtotal,
    itemDiscount: 0,
    promoDiscount: money(dto.discount_amount),
    taxAmount: money(dto.tax_amount),
    deliveryFee: 0,
    totalAmount: money(dto.total_amount),
    paymentMethod: FRONTEND_METHOD[dto.payment_method ?? ''] ?? 'upi',
    paymentStatus: toPaymentStatus(dto.payment_status),
    transactionId: dto.transaction_id ?? '',
    collectionStatus: toCollectionStatus(dto.status),
    createdAt: dto.created_at ?? new Date().toISOString(),
    collectedAt: dto.collected_at ?? undefined,
    collectedBy: dto.collected_by_name ?? undefined,
    readyAt: dto.ready_at ?? undefined,
    reservationExpiresAt: dto.reservation_expires_at ?? undefined,
    ...extra,
  };
}

async function allPages(path: string, maxPages = 5): Promise<OrderViewDto[]> {
  const items: OrderViewDto[] = [];
  const sep = path.includes('?') ? '&' : '?';
  for (let page = 1; page <= maxPages; page += 1) {
    const res = await api.get<PageDto<OrderViewDto>>(`${path}${sep}page=${page}&page_size=100`);
    items.push(...res.items);
    if (items.length >= res.total || res.items.length === 0) break;
  }
  return items;
}

export interface PlaceOrderInput {
  pantryId: string;
  items: { productId: string; quantity: number }[];
  promoCode?: string;
  idempotencyKey: string;
}

export const ordersApi = {
  // ----- Students -----
  /** The same idempotency key on a retry returns the existing order instead of creating another. */
  placeOrder(input: PlaceOrderInput): Promise<OrderViewDto> {
    return apiRequest<OrderViewDto>('/orders', {
      method: 'POST',
      headers: { 'Idempotency-Key': input.idempotencyKey },
      body: JSON.stringify({
        pantry_id: toApiId(input.pantryId),
        items: input.items.map((i) => ({ product_id: toApiId(i.productId), quantity: i.quantity })),
        promo_code: input.promoCode?.trim() || null,
      }),
    });
  },

  myOrders: () => allPages('/orders', 2),

  myOrder: (orderId: string) => api.get<OrderViewDto>(`/orders/${toApiId(orderId)}`),

  payDemo(orderId: string, method: PaymentMethod, simulateSuccess: boolean): Promise<DemoPaymentDto> {
    return api.post<DemoPaymentDto>(`/orders/${toApiId(orderId)}/pay`, {
      payment_method: SERVER_METHOD[method],
      simulate_success: simulateSuccess,
    });
  },

  receipt: (orderId: string) => api.get<ReceiptDto>(`/orders/${toApiId(orderId)}/receipt`),

  // ----- Pantry counter -----
  /** Open queue (paid, not yet collected) plus the most recent collections. */
  async staffOrders(): Promise<OrderViewDto[]> {
    const [open, collected] = await Promise.all([
      allPages('/admin/orders'),
      api.get<PageDto<OrderViewDto>>('/admin/orders?status=collected&page=1&page_size=100'),
    ]);
    return [...open, ...collected.items];
  },

  markReady: (orderId: string) => api.post<OrderViewDto>(`/admin/orders/${toApiId(orderId)}/ready`),

  lookup: (code: string, pantryId?: string) =>
    api.post<OrderViewDto>('/admin/orders/lookup', {
      code,
      pantry_id: pantryId ? toApiId(pantryId) : null,
    }),

  pickup: (code: string, pantryId?: string) =>
    api.post<OrderViewDto>('/admin/orders/pickup', {
      code,
      pantry_id: pantryId ? toApiId(pantryId) : null,
    }),
};
