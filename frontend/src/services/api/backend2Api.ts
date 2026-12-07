/**
 * Backend 2 (pantries, catalogue, inventory, alerts, offers) API calls, plus mappers
 * between the FastAPI responses and the frontend's existing types in `@/types`.
 *
 * The rest of the app keeps using `Pantry`, `Product`, `PantryInventoryItem` and `Offer`,
 * so pages work the same in mock and API mode.
 */
import { api } from '@/services/apiClient';
import {
  Hostel,
  Offer,
  Pantry,
  PantryInventoryItem,
  PantryStatus,
  Product,
  ProductCategory,
  PRODUCT_CATEGORIES,
  University,
} from '@/types';
import { createProductArt } from '@/utils/productArt';
import { decodePantryQr } from '@/utils/qrPayload';

const PANTRY_TIMEZONE = 'Asia/Kolkata';
const NO_EXPIRY = '2099-12-31';
const MAX_PAGE_SIZE = 100;

// ---------- Response shapes (match backend/app/schemas) ----------

export interface PageDto<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface ItemListDto<T> {
  items: T[];
}

export interface PantryDto {
  pantry_id: number;
  university_id: number;
  hostel_id: number | null;
  code: string;
  name: string;
  location: string | null;
  opening_time: string | null; // "07:00:00"
  closing_time: string | null;
  is_active: boolean;
  is_open_now: boolean;
  qr_token?: string; // admin only
  qr_payload?: string; // admin only: exact text encoded in the QR
}

export interface ProductDto {
  product_id: number;
  name: string;
  description: string | null;
  category: string;
  image_url: string | null;
  is_active: boolean;
}

export interface CatalogueItemDto {
  inventory_id: number;
  product: ProductDto;
  selling_price: string;
  available_qty: number;
  reorder_threshold: number;
  expiry_date: string | null;
  is_low_stock: boolean;
  is_near_expiry: boolean;
  purchasable: boolean;
}

export interface InventoryRowDto {
  inventory_id: number;
  pantry_id: number;
  pantry_name: string;
  product_id: number;
  product_name: string;
  category: string;
  product_is_active: boolean;
  selling_price: string;
  available_quantity: number;
  reserved_quantity: number;
  sellable_quantity: number;
  expired_quantity: number;
  reorder_level: number;
  next_expiry: string | null;
  is_low_stock: boolean;
  is_out_of_stock: boolean;
  is_near_expiry: boolean;
}

export interface OfferDto {
  offer_id: number;
  name: string;
  description: string | null;
  code: string | null;
  discount_type: 'percentage' | 'fixed';
  discount_value: string;
  min_order_amount: string;
  max_discount_amount: string | null;
  product_id: number | null;
  pantry_id: number | null;
  university_id: number | null;
  student_exclusive: boolean;
  start_at: string;
  end_at: string;
  is_active: boolean;
}

export interface DiscrepancyDto {
  transaction_id: number;
  inventory_id: number;
  quantity_change: number;
  notes: string | null;
  created_at: string | null;
}

export interface AlertsDto {
  discrepancies: DiscrepancyDto[];
}

interface UniversityOptionDto {
  id: number;
  name: string;
  short_name: string | null;
  city: string | null;
  email_domain: string | null;
  hostels: { id: number; name: string }[];
}

export interface PantryScanDto {
  pantry: PantryDto;
  catalogue_url: string;
}

// ---------- Small helpers ----------

export const toId = (id: number | null | undefined): string => (id == null ? '' : String(id));

/** Frontend ids are strings; backend ids are integers. Mock ids ("pantry-gbu-1") are rejected. */
export function toApiId(id: string): number {
  const n = Number(id);
  if (!Number.isInteger(n) || n <= 0) throw new Error(`"${id}" is not a server id. Reload the page.`);
  return n;
}

export const money = (value: string | number | null | undefined): number => {
  const n = typeof value === 'number' ? value : Number(value ?? 0);
  return Number.isFinite(n) ? n : 0;
};

/** ISO datetime -> YYYY-MM-DD in the pantry's local time zone (expiry dates are local days). */
export function toLocalYmd(iso: string | null | undefined): string {
  if (!iso) return NO_EXPIRY;
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: PANTRY_TIMEZONE,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(new Date(iso));
}

function yesterdayYmd(): string {
  const d = new Date();
  d.setDate(d.getDate() - 1);
  return toLocalYmd(d.toISOString());
}

export function toCategory(category: string): ProductCategory {
  return (PRODUCT_CATEGORIES as string[]).includes(category)
    ? (category as ProductCategory)
    : 'Snacks and biscuits';
}

// ---------- Opening hours: "07:00:00" <-> "7:00 AM – 2:30 AM" ----------

function formatTime(value: string): string {
  const [hStr, mStr] = value.split(':');
  const h = Number(hStr);
  const suffix = h >= 12 ? 'PM' : 'AM';
  const h12 = h % 12 === 0 ? 12 : h % 12;
  return `${h12}:${mStr} ${suffix}`;
}

export function formatOperatingHours(opening: string | null, closing: string | null): string {
  if (!opening || !closing) return 'Open 24 hours';
  return `${formatTime(opening)} – ${formatTime(closing)}`;
}

/** Parses "7:00 AM – 2:30 AM" (or "07:00 - 02:30"). Anything without two times means 24 hours. */
export function parseOperatingHours(text: string): { opening_time: string | null; closing_time: string | null } {
  const matches = [...text.matchAll(/(\d{1,2})(?::(\d{2}))?\s*(AM|PM)?/gi)].filter((m) => m[2] || m[3]);
  if (matches.length < 2) return { opening_time: null, closing_time: null };
  const toTime = (m: RegExpMatchArray) => {
    let h = Number(m[1]) % 24;
    const min = Number(m[2] ?? 0);
    const ampm = m[3]?.toUpperCase();
    if (ampm === 'PM' && h < 12) h += 12;
    if (ampm === 'AM' && h === 12) h = 0;
    return `${String(h).padStart(2, '0')}:${String(min).padStart(2, '0')}:00`;
  };
  return { opening_time: toTime(matches[0]), closing_time: toTime(matches[1]) };
}

// ---------- Mappers: backend -> frontend ----------

/**
 * Students see "open" only while the pantry is open right now; admins see whether it is
 * active at all ("closed" = deactivated), because that is what their Close/Reopen button changes.
 */
export function toPantry(dto: PantryDto, audience: 'student' | 'admin'): Pantry {
  const status: PantryStatus =
    audience === 'admin' ? (dto.is_active ? 'open' : 'closed') : dto.is_open_now ? 'open' : 'closed';
  return {
    id: toId(dto.pantry_id),
    code: dto.code,
    name: dto.name,
    universityId: toId(dto.university_id),
    hostelId: dto.hostel_id ? toId(dto.hostel_id) : undefined,
    location: dto.location ?? '',
    operatingHours: formatOperatingHours(dto.opening_time, dto.closing_time),
    status,
    attendantName: 'Counter attendant',
    distanceLabel: 'On campus',
    // The backend QR holds a secret token (SCP-PANTRY:<token>), so posters can't be guessed from the code.
    qrValue: dto.qr_payload || dto.code,
  };
}

export function toProduct(dto: ProductDto, sellingPrice = 0): Product {
  const category = toCategory(dto.category);
  return {
    id: toId(dto.product_id),
    sku: `P-${dto.product_id}`,
    name: dto.name,
    brand: '',
    category,
    description: dto.description ?? '',
    mrp: sellingPrice,
    sellingPrice,
    taxRatePercent: 0,
    unit: '1 unit',
    imageUrl: dto.image_url || createProductArt(dto.name, `₹${sellingPrice}`, category),
    isActive: dto.is_active,
    isBundle: category === 'Student bundles',
  };
}

export function catalogueToState(pantryId: string, items: CatalogueItemDto[]) {
  const products = items.map((item) => toProduct(item.product, money(item.selling_price)));
  const inventory: PantryInventoryItem[] = items.map((item) => ({
    id: toId(item.inventory_id),
    pantryId,
    productId: toId(item.product.product_id),
    availableQty: item.available_qty, // already excludes expired units
    reservedQty: 0,
    reorderThreshold: item.reorder_threshold,
    expiryDate: toLocalYmd(item.expiry_date),
    sellingPrice: money(item.selling_price),
  }));
  return { products, inventory };
}

export function toInventoryItem(row: InventoryRowDto): PantryInventoryItem {
  const onlyExpiredLeft = row.expired_quantity > 0 && row.sellable_quantity === 0;
  return {
    id: toId(row.inventory_id),
    pantryId: toId(row.pantry_id),
    productId: toId(row.product_id),
    availableQty: row.sellable_quantity,
    reservedQty: row.reserved_quantity,
    reorderThreshold: row.reorder_level,
    // Only expired units left -> show as expired so "Fresh Batch" appears.
    expiryDate: onlyExpiredLeft ? yesterdayYmd() : toLocalYmd(row.next_expiry),
    sellingPrice: money(row.selling_price),
    expiredQty: row.expired_quantity,
  };
}

export function toOffer(dto: OfferDto): Offer {
  return {
    id: toId(dto.offer_id),
    code: dto.code ?? '',
    title: dto.name,
    description: dto.description ?? '',
    discountType: dto.discount_type === 'percentage' ? 'percent' : 'flat',
    discountValue: money(dto.discount_value),
    minOrderAmount: money(dto.min_order_amount),
    maxDiscount: dto.max_discount_amount == null ? undefined : money(dto.max_discount_amount),
    validUntil: toLocalYmd(dto.end_at),
    isActive: dto.is_active,
    studentExclusive: dto.student_exclusive,
  };
}

function toUniversity(dto: UniversityOptionDto): University {
  const universityId = toId(dto.id);
  return {
    id: universityId,
    name: dto.name,
    shortName: dto.short_name || dto.name,
    city: dto.city || '',
    emailDomain: dto.email_domain || '',
    hostels: dto.hostels.map(
      (h): Hostel => ({ id: toId(h.id), name: h.name, blockCode: '', universityId })
    ),
  };
}

// ---------- Mappers: frontend -> backend ----------

export function toPantryPayload(p: Partial<Pantry>) {
  const body: Record<string, unknown> = {};
  if (p.name !== undefined) body.name = p.name;
  if (p.code !== undefined) body.code = p.code;
  if (p.location !== undefined) body.location = p.location || null;
  if (p.hostelId !== undefined) body.hostel_id = p.hostelId ? toApiId(p.hostelId) : null;
  if (p.operatingHours !== undefined) Object.assign(body, parseOperatingHours(p.operatingHours));
  if (p.status !== undefined) body.is_active = p.status === 'open';
  return body;
}

/** The backend keeps the list of fields a product has small; price lives on each pantry's stock row. */
export function toProductPayload(p: Partial<Product>) {
  const body: Record<string, unknown> = {};
  if (p.name !== undefined) body.name = p.name;
  if (p.description !== undefined) body.description = p.description || null;
  if (p.category !== undefined) body.category = p.category;
  // Generated artwork is a long data: URL; the server only stores real image links.
  if (p.imageUrl !== undefined) body.image_url = p.imageUrl.startsWith('data:') ? null : p.imageUrl || null;
  if (p.isActive !== undefined) body.is_active = p.isActive;
  return body;
}

function endOfLocalDayIso(ymd: string): string {
  return `${ymd}T23:59:59+05:30`;
}

export function toOfferPayload(o: Partial<Offer>, isCreate: boolean) {
  const body: Record<string, unknown> = {};
  if (o.title !== undefined) body.name = o.title;
  if (o.description !== undefined) body.description = o.description || null;
  if (o.code !== undefined) body.code = o.code ? o.code.trim().toUpperCase() : null;
  // The server fixes discount type and audience when an offer is created (update ignores them).
  if (isCreate && o.discountType !== undefined) body.discount_type = o.discountType === 'percent' ? 'percentage' : 'fixed';
  if (isCreate && o.studentExclusive !== undefined) body.student_exclusive = o.studentExclusive;
  if (o.discountValue !== undefined) body.discount_value = o.discountValue;
  if (o.minOrderAmount !== undefined) body.min_order_amount = o.minOrderAmount;
  if (o.maxDiscount !== undefined) body.max_discount_amount = o.maxDiscount || null;
  if (o.isActive !== undefined && !isCreate) body.is_active = o.isActive;
  if (o.validUntil !== undefined) body.end_at = endOfLocalDayIso(o.validUntil);
  if (isCreate) body.start_at = new Date().toISOString();
  return body;
}

/** Scanned or typed text -> what POST /pantries/scan accepts. */
export function toScanCode(raw: string): string {
  const trimmed = raw.trim();
  // Old frontend posters encode "SCP:PANTRY:<code>"; the backend takes the bare code.
  if (trimmed.toUpperCase().startsWith('SCP:PANTRY:') || trimmed.startsWith('{')) {
    return decodePantryQr(trimmed) ?? trimmed;
  }
  return trimmed; // "SCP-PANTRY:<token>" from server posters, or a typed code
}

// ---------- Endpoints ----------

async function fetchAllPages<T>(path: string, query: Record<string, string> = {}): Promise<T[]> {
  const items: T[] = [];
  for (let page = 1; ; page += 1) {
    const params = new URLSearchParams({ ...query, page: String(page), page_size: String(MAX_PAGE_SIZE) });
    const res = await api.get<PageDto<T>>(`${path}?${params}`);
    items.push(...res.items);
    if (items.length >= res.total || res.items.length === 0) return items;
  }
}

export const backend2Api = {
  // Universities (public; used to replace the mock directory at startup)
  async universities(): Promise<University[]> {
    const res = await api.get<ItemListDto<UniversityOptionDto>>('/universities');
    return res.items.map(toUniversity);
  },

  // Student side
  async studentPantries(): Promise<Pantry[]> {
    const res = await api.get<ItemListDto<PantryDto>>('/pantries');
    return res.items.map((p) => toPantry(p, 'student'));
  },
  async scanPantry(raw: string): Promise<Pantry> {
    const res = await api.post<PantryScanDto>('/pantries/scan', { code: toScanCode(raw) });
    return toPantry(res.pantry, 'student');
  },
  async pantryCatalogue(pantryId: string) {
    const items = await fetchAllPages<CatalogueItemDto>(`/pantries/${toApiId(pantryId)}/products`);
    return catalogueToState(pantryId, items);
  },
  async pantryOffers(pantryId: string): Promise<Offer[]> {
    const res = await api.get<ItemListDto<OfferDto>>(`/pantries/${toApiId(pantryId)}/offers`);
    return res.items.map(toOffer);
  },

  // Staff: reads
  async adminPantries(): Promise<Pantry[]> {
    return (await fetchAllPages<PantryDto>('/admin/pantries')).map((p) => toPantry(p, 'admin'));
  },
  async adminProducts(): Promise<ProductDto[]> {
    return fetchAllPages<ProductDto>('/admin/products');
  },
  async inventoryRows(): Promise<InventoryRowDto[]> {
    return fetchAllPages<InventoryRowDto>('/admin/inventory');
  },
  async adminOffers(): Promise<Offer[]> {
    return (await fetchAllPages<OfferDto>('/admin/offers')).map(toOffer);
  },
  async alerts(): Promise<AlertsDto> {
    return api.get<AlertsDto>('/admin/alerts');
  },

  // Pantries
  createPantry: (p: Omit<Pantry, 'id' | 'qrValue'>) =>
    api.post<PantryDto>('/admin/pantries', { ...toPantryPayload(p), university_id: toApiId(p.universityId) }),
  updatePantry: (id: string, p: Partial<Pantry>) => api.patch<PantryDto>(`/admin/pantries/${toApiId(id)}`, toPantryPayload(p)),
  deactivatePantry: (id: string) => api.delete<void>(`/admin/pantries/${toApiId(id)}`),

  // Products
  createProduct: (p: Partial<Product>) => api.post<ProductDto>('/admin/products', toProductPayload(p)),
  updateProduct: (id: string, p: Partial<Product>) => api.patch<ProductDto>(`/admin/products/${toApiId(id)}`, toProductPayload(p)),
  deactivateProduct: (id: string) => api.delete<void>(`/admin/products/${toApiId(id)}`),

  // Inventory
  addProductToPantry: (body: {
    pantryId: string;
    productId: string;
    sellingPrice: number;
    reorderLevel: number;
    initialQuantity: number;
    expiryDate: string | null;
  }) =>
    api.post<InventoryRowDto>('/admin/inventory', {
      pantry_id: toApiId(body.pantryId),
      product_id: toApiId(body.productId),
      selling_price: body.sellingPrice,
      reorder_level: body.reorderLevel,
      initial_quantity: body.initialQuantity,
      expiry_date: body.expiryDate,
    }),
  updateInventory: (id: string, body: { selling_price?: number; reorder_level?: number }) =>
    api.patch<InventoryRowDto>(`/admin/inventory/${toApiId(id)}`, body),
  stockIn: (id: string, quantity: number, expiryDate: string | null, notes?: string) =>
    api.post<InventoryRowDto>(`/admin/inventory/${toApiId(id)}/stock-in`, {
      quantity,
      expiry_date: expiryDate,
      notes: notes ?? null,
    }),
  reconcile: (id: string, countedQuantity: number, notes: string) =>
    api.post<{ difference: number }>(`/admin/inventory/${toApiId(id)}/reconcile`, {
      counted_quantity: countedQuantity,
      notes,
    }),
  writeOffExpired: (id: string) =>
    api.post<{ written_off: number; expired_still_reserved: number }>(
      `/admin/inventory/${toApiId(id)}/write-off-expired`
    ),

  // Offers
  createOffer: (o: Omit<Offer, 'id'>) => api.post<OfferDto>('/admin/offers', toOfferPayload(o, true)),
  updateOffer: (id: string, o: Partial<Offer>) => api.patch<OfferDto>(`/admin/offers/${toApiId(id)}`, toOfferPayload(o, false)),
  deactivateOffer: (id: string) => api.delete<void>(`/admin/offers/${toApiId(id)}`),
};
