export type ProductCategory =
  | 'Instant noodles'
  | 'Snacks and biscuits'
  | 'Beverages'
  | 'Dairy and breakfast'
  | 'Chocolates'
  | 'Healthy snacks'
  | 'Student bundles';

export const PRODUCT_CATEGORIES: ProductCategory[] = [
  'Instant noodles',
  'Snacks and biscuits',
  'Beverages',
  'Dairy and breakfast',
  'Chocolates',
  'Healthy snacks',
  'Student bundles',
];

export interface Hostel {
  id: string;
  name: string;
  blockCode: string;
  universityId: string;
}

export interface University {
  id: string;
  name: string;
  shortName: string;
  city: string;
  emailDomain: string;
  hostels: Hostel[];
}

export interface StudentAccount {
  id: string;
  name: string;
  email: string;
  universityId: string;
  hostelId: string;
  studentRollNo: string;
  verificationStatus: VerificationStatus;
  institutionalEmailVerified: boolean;
  idCardFileName?: string;
  rejectionReason?: string;
  createdAt: string;
}

export interface AttendantAccount {
  id: string;
  name: string;
  email: string;
  assignedPantryId: string;
  shift: string;
}

export interface AdminAccount {
  id: string;
  name: string;
  email: string;
  title: string;
}

export type PantryStatus = 'open' | 'closed' | 'maintenance';

export interface Pantry {
  id: string;
  code: string;
  name: string;
  universityId: string;
  hostelId?: string;
  location: string;
  operatingHours: string;
  status: PantryStatus;
  attendantName: string;
  distanceLabel: string;
  qrValue: string;
}

export interface Product {
  id: string;
  sku: string;
  name: string;
  brand: string;
  category: ProductCategory;
  description: string;
  mrp: number;
  sellingPrice: number;
  taxRatePercent: number;
  unit: string;
  imageUrl: string;
  isActive: boolean;
  isFeatured?: boolean;
  isBundle?: boolean;
  bundleItems?: string[];
  tags?: string[];
}

export interface PantryInventoryItem {
  id: string;
  pantryId: string;
  productId: string;
  availableQty: number;
  reservedQty: number;
  reorderThreshold: number;
  expiryDate: string; // YYYY-MM-DD
  discrepancyCount?: number;
  discrepancyNote?: string;
  /** API mode: price is set per pantry on the stock row, not on the product. */
  sellingPrice?: number;
  /** API mode: units in expired batches still on the shelf (not sellable). */
  expiredQty?: number;
}

export interface CartItem {
  productId: string;
  pantryId: string;
  quantity: number;
}

export type PaymentMethod = 'upi' | 'swiggy_pay' | 'card' | 'netbanking';

export type PaymentStatus = 'paid' | 'failed' | 'pending';

// preparing: paid, the pantry is packing it (API mode: the counter marks it ready).
export type CollectionStatus = 'preparing' | 'ready_for_collection' | 'collected' | 'cancelled';

export type UserRole = 'student' | 'attendant' | 'admin' | 'pantry_manager';

export type VerificationStatus = 'pending' | 'verified' | 'rejected' | 'under_review' | 'expired';

export interface OrderItem {
  productId: string;
  name: string;
  unit: string;
  quantity: number;
  mrp: number;
  unitPrice: number;
  taxRatePercent: number;
  lineTotal: number;
  imageUrl: string;
}

export interface Order {
  id: string;
  receiptCode: string;
  qrPayload: string;
  idempotencyKey?: string;
  studentId: string;
  studentName: string;
  studentEmail: string;
  universityId: string;
  pantryId: string;
  pantryName: string;
  pantryLocation: string;
  items: OrderItem[];
  subtotalMrp: number;
  itemDiscount: number;
  promoCode?: string;
  promoDiscount: number;
  taxAmount: number;
  deliveryFee: number; // Always 0
  totalAmount: number;
  paymentMethod: PaymentMethod;
  paymentStatus: PaymentStatus;
  transactionId: string;
  collectionStatus: CollectionStatus;
  createdAt: string;
  collectedAt?: string;
  collectedBy?: string;
  readyAt?: string;
  /** API mode: when an unpaid order's stock reservation runs out. */
  reservationExpiresAt?: string;
}

export interface Offer {
  id: string;
  code: string;
  title: string;
  description: string;
  discountType: 'flat' | 'percent';
  discountValue: number;
  minOrderAmount: number;
  maxDiscount?: number;
  validUntil: string;
  isActive: boolean;
  studentExclusive: boolean;
}

export interface DailySalesPoint {
  date: string;
  sales: number;
  orders: number;
}

export interface MonthlySalesPoint {
  month: string;
  sales: number;
  orders: number;
}

export interface ApiResponse<T> {
  success: boolean;
  data: T;
  message?: string;
  errorCode?: string;
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  page: number;
  pageSize: number;
}

export interface ApiErrorPayload {
  detail: string;
  errorCode?: string;
  statusCode: number;
}
