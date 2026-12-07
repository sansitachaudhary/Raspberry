import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import {
  AdminAccount,
  AttendantAccount,
  CartItem,
  Offer,
  Order,
  Pantry,
  PantryInventoryItem,
  PaymentMethod,
  Product,
  StudentAccount,
  UserRole,
  VerificationStatus,
} from '@/types';
import {
  DEMO_ADMIN,
  DEMO_ATTENDANT,
  INITIAL_INVENTORY,
  INITIAL_OFFERS,
  INITIAL_ORDERS,
  INITIAL_PANTRIES,
  INITIAL_PRODUCTS,
  INITIAL_STUDENTS,
} from '@/data/mockData';
import { authService } from '@/services/authService';
import { orderService } from '@/services/orderService';
import { pantryService } from '@/services/pantryService';
import { isApiMode, normalizeApiError } from '@/services/apiClient';
import { authApi } from '@/services/api/authApi';
import {
  AlertsDto,
  backend2Api,
  InventoryRowDto,
  toId,
  toInventoryItem,
  toProduct,
} from '@/services/api/backend2Api';
import { apiSession } from '@/services/api/session';
import { ordersApi, toOrder } from '@/services/api/ordersApi';
import { isProductExpired } from '@/utils/format';
import { encodePantryQr } from '@/utils/qrPayload';

const API_MODE = isApiMode();

/** Status of server calls in API mode, shown by <ApiStatusBanner />. */
export interface ApiStatus {
  loading: boolean;
  error: string | null;
  notice: string | null;
}

function ymdInDays(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() + days);
  return d.toISOString().slice(0, 10);
}

interface AppState {
  // API mode (VITE_APP_MODE=api)
  apiStatus: ApiStatus;
  loginWithApi: (
    role: UserRole,
    email: string,
    password: string
  ) => Promise<{ success: boolean; message: string; verified?: boolean }>;
  refreshFromApi: () => Promise<void>;
  loadPantryCatalogue: (pantryId: string) => Promise<void>;
  clearApiStatus: () => void;

  // Active session & role
  activeRole: UserRole | null;
  currentStudentId: string | null;
  attendantAccount: AttendantAccount | null;
  adminAccount: AdminAccount | null;

  // In-memory only (never persisted to localStorage)
  idCardPreviews: Record<string, string>;

  // Master data (persisted for live demo mutations)
  students: StudentAccount[];
  pantries: Pantry[];
  products: Product[];
  inventory: PantryInventoryItem[];
  orders: Order[];
  offers: Offer[];

  // Student shopping session
  selectedPantryId: string | null;
  cart: CartItem[];
  appliedPromoCode: string;

  // Actions: Auth & Role Switching
  loginStudent: (email: string, password: string) => { success: boolean; message: string };
  registerStudent: (payload: {
    name: string;
    email: string;
    password: string;
    universityId: string;
    hostelId: string;
    studentRollNo: string;
  }) => { success: boolean; message: string };
  loginAttendant: (email: string, pantryId: string) => void;
  loginAdmin: (email: string) => void;
  logout: () => void;
  switchDemoRole: (role: UserRole) => void;
  selectStudentDemoAccount: (studentId: string) => void;

  // Actions: Student Verification
  submitVerification: (payload: {
    institutionalEmailVerified?: boolean;
    idCardFileName?: string;
    idCardPreviewUrl?: string;
    simulateStatus?: VerificationStatus;
    rejectionReason?: string;
  }) => void;
  retryVerification: () => void;

  // Actions: Pantry & Cart
  selectPantry: (pantryId: string) => void;
  addToCart: (productId: string, pantryId: string) => { ok: boolean; message?: string };
  updateCartQuantity: (productId: string, quantity: number) => { ok: boolean; message?: string };
  removeFromCart: (productId: string) => void;
  clearCart: () => void;
  setPromoCode: (code: string) => void;

  // Actions: Checkout & Orders
  placeSimulatedOrder: (params: {
    paymentMethod: PaymentMethod;
    simulateSuccess: boolean;
    idempotencyKey?: string;
  }) => { success: boolean; order: Order | null; message: string; transactionId: string };
  /** API mode: places the cart as a server order, then pays for it with the demo payment endpoint. */
  placeApiOrder: (params: {
    paymentMethod: PaymentMethod;
    simulateSuccess: boolean;
    idempotencyKey: string;
  }) => Promise<{ success: boolean; order: Order | null; message: string; transactionId: string }>;
  /** API mode: reloads one of the student's orders with its receipt number and pickup QR. */
  loadOrderReceipt: (orderId: string) => Promise<boolean>;

  // Actions: Attendant
  setAttendantPantry: (pantryId: string) => void;
  confirmOrderCollection: (orderId: string) => { success: boolean; message: string; order?: Order };
  // API mode: the pantry counter (admins, pantry managers, assigned attendants)
  lookupReceipt: (code: string, pantryId?: string) => Promise<{ success: boolean; message: string; order?: Order }>;
  markOrderReady: (orderId: string) => Promise<boolean>;
  confirmPickup: (code: string, pantryId?: string) => Promise<{ success: boolean; message: string; order?: Order }>;

  // Actions: Admin. Each resolves to true on success (API mode reports errors in apiStatus).
  addProduct: (product: Omit<Product, 'id'>, initialStock?: number) => Promise<boolean>;
  updateProduct: (productId: string, updates: Partial<Product>) => Promise<boolean>;
  deleteProduct: (productId: string) => Promise<boolean>;
  updateInventoryItem: (inventoryId: string, updates: Partial<PantryInventoryItem>) => Promise<boolean>;
  restockInventory: (inventoryId: string, quantity: number) => Promise<boolean>;
  replaceExpiredBatch: (inventoryId: string) => Promise<boolean>;
  addPantry: (pantry: Omit<Pantry, 'id' | 'qrValue'>) => Promise<boolean>;
  updatePantry: (pantryId: string, updates: Partial<Pantry>) => Promise<boolean>;
  deletePantry: (pantryId: string) => Promise<boolean>;
  addOffer: (offer: Omit<Offer, 'id'>) => Promise<boolean>;
  updateOffer: (offerId: string, updates: Partial<Offer>) => Promise<boolean>;
  deleteOffer: (offerId: string) => Promise<boolean>;
  resetDemoState: () => void;
}

// In API mode the app starts empty and loads everything from the server after sign-in.
const initialData = API_MODE
  ? {
      currentStudentId: null,
      students: [] as StudentAccount[],
      pantries: [] as Pantry[],
      products: [] as Product[],
      inventory: [] as PantryInventoryItem[],
      orders: [] as Order[],
      offers: [] as Offer[],
      selectedPantryId: null,
    }
  : {
      currentStudentId: INITIAL_STUDENTS[0].id as string | null,
      students: INITIAL_STUDENTS,
      pantries: INITIAL_PANTRIES,
      products: INITIAL_PRODUCTS,
      inventory: INITIAL_INVENTORY,
      orders: INITIAL_ORDERS,
      offers: INITIAL_OFFERS,
      selectedPantryId: INITIAL_PANTRIES[0].id as string | null,
    };

/** Stock row + any recent count discrepancy from GET /admin/alerts (feeds the "Discrepancies" filter). */
function toInventoryItemWithAlerts(row: InventoryRowDto, alerts: AlertsDto | null): PantryInventoryItem {
  const item = toInventoryItem(row);
  const latest = alerts?.discrepancies.find((d) => d.inventory_id === row.inventory_id);
  if (!latest) return item;
  const change = latest.quantity_change;
  return {
    ...item,
    discrepancyCount: Math.abs(change),
    discrepancyNote: latest.notes || `shelf count was ${change > 0 ? '+' : ''}${change} vs system`,
  };
}

/** Attendants can't list pantries directly; their stock rows say which pantries they manage. */
function pantriesFromRows(rows: InventoryRowDto[]): Pantry[] {
  const seen = new Map<number, Pantry>();
  for (const row of rows) {
    if (seen.has(row.pantry_id)) continue;
    seen.set(row.pantry_id, {
      id: toId(row.pantry_id),
      code: '',
      name: row.pantry_name,
      universityId: '',
      location: '',
      operatingHours: '',
      status: 'open',
      attendantName: '',
      distanceLabel: '',
      qrValue: '',
    });
  }
  return [...seen.values()];
}

function productsFromRows(rows: InventoryRowDto[]): Product[] {
  const seen = new Map<number, Product>();
  for (const row of rows) {
    if (seen.has(row.product_id)) continue;
    seen.set(
      row.product_id,
      toProduct(
        {
          product_id: row.product_id,
          name: row.product_name,
          description: null,
          category: row.category,
          image_url: null,
          is_active: row.product_is_active,
        },
        Number(row.selling_price)
      )
    );
  }
  return [...seen.values()];
}

export const useAppStore = create<AppState>()(
  persist(
    (set, get) => {
      /** Runs a server change, reports failures in apiStatus, then reloads from the server. */
      const runApi = async (work: () => Promise<unknown>, notice?: string): Promise<boolean> => {
        set({ apiStatus: { loading: true, error: null, notice: null } });
        try {
          await work();
          set({ apiStatus: { loading: false, error: null, notice: notice ?? null } });
          await get().refreshFromApi();
          return true;
        } catch (err) {
          set({ apiStatus: { loading: false, error: normalizeApiError(err).message, notice: null } });
          // Reload anyway: part of a multi-step change may have been saved.
          await get().refreshFromApi();
          return false;
        }
      };

      const inventoryRow = (inventoryId: string) => get().inventory.find((i) => i.id === inventoryId);
      let refreshInFlight: Promise<void> | null = null;

      return {
      activeRole: null,
      attendantAccount: null,
      adminAccount: null,
      idCardPreviews: {},
      ...initialData,
      cart: [],
      appliedPromoCode: '',
      apiStatus: { loading: false, error: null, notice: null },

      clearApiStatus: () => set({ apiStatus: { loading: false, error: null, notice: null } }),

      loginWithApi: async (role, email, password) => {
        set({ apiStatus: { loading: true, error: null, notice: null } });
        try {
          const account = await authApi.login(email, password, role);
          if (account.role === 'student') {
            set({
              activeRole: 'student',
              students: [account.student],
              currentStudentId: account.student.id,
              cart: [],
              appliedPromoCode: '',
            });
          } else if (account.role === 'admin') {
            set({ activeRole: 'admin', adminAccount: account.admin });
          } else {
            set({ activeRole: 'attendant', attendantAccount: account.attendant });
          }
          set({ apiStatus: { loading: false, error: null, notice: null } });
          await get().refreshFromApi();
          return {
            success: true,
            message: 'Signed in',
            verified: account.role === 'student' ? account.student.verificationStatus === 'verified' : undefined,
          };
        } catch (err) {
          const message = err instanceof Error ? normalizeApiError(err).message : 'Sign-in failed';
          set({ apiStatus: { loading: false, error: null, notice: null } });
          return { success: false, message };
        }
      },

      refreshFromApi: async () => {
        if (!API_MODE || !apiSession.getToken()) return;
        // Sign-in, layouts and React StrictMode can all ask at once: share one round of requests.
        if (refreshInFlight) return refreshInFlight;
        refreshInFlight = (async () => {
        const role = get().activeRole;
        try {
          if (role === 'student') {
            const student = get().students.find((s) => s.id === get().currentStudentId);
            // Unverified students can't list pantries (the server answers 403).
            if (!student || student.verificationStatus !== 'verified') return;
            const pantries = await backend2Api.studentPantries();
            const current = pantries.find((p) => p.id === get().selectedPantryId);
            const selected =
              (current?.status === 'open' ? current : undefined) ??
              pantries.find((p) => p.status === 'open') ??
              pantries[0];
            set({ pantries, selectedPantryId: selected?.id ?? null });
            if (selected) await get().loadPantryCatalogue(selected.id);
            const orders = await ordersApi.myOrders();
            const known = new Map(get().orders.map((o) => [o.id, o]));
            set({
              orders: orders.map((dto) => {
                // Keep a QR loaded earlier: the list doesn't carry it.
                const previous = known.get(String(dto.order_id));
                return toOrder(dto, get().products, {
                  studentId: get().currentStudentId ?? '',
                  ...(previous?.qrPayload ? { qrPayload: previous.qrPayload } : {}),
                });
              }),
            });
          } else if (role === 'admin') {
            const [pantries, productDtos, rows, offers, alerts, orderDtos] = await Promise.all([
              backend2Api.adminPantries(),
              backend2Api.adminProducts(),
              backend2Api.inventoryRows(),
              backend2Api.adminOffers(),
              backend2Api.alerts(),
              ordersApi.staffOrders(),
            ]);
            const inventory = rows.map((row) => toInventoryItemWithAlerts(row, alerts));
            const priceByProduct = new Map<string, number>();
            for (const item of inventory) {
              if (!priceByProduct.has(item.productId)) priceByProduct.set(item.productId, item.sellingPrice ?? 0);
            }
            const products = productDtos.map((p) => toProduct(p, priceByProduct.get(String(p.product_id)) ?? 0));
            set({ pantries, products, inventory, offers, orders: orderDtos.map((dto) => toOrder(dto, products)) });
          } else if (role === 'attendant') {
            const [rows, orderDtos] = await Promise.all([backend2Api.inventoryRows(), ordersApi.staffOrders()]);
            const pantries = pantriesFromRows(rows);
            const products = productsFromRows(rows);
            const inventory = rows.map((row) => toInventoryItemWithAlerts(row, null));
            const account = get().attendantAccount;
            const assigned = pantries.some((p) => p.id === account?.assignedPantryId)
              ? account?.assignedPantryId
              : pantries[0]?.id;
            set({
              pantries,
              products,
              inventory,
              orders: orderDtos.map((dto) => toOrder(dto, products)),
              attendantAccount: account ? { ...account, assignedPantryId: assigned ?? '' } : account,
              apiStatus: pantries.length
                ? get().apiStatus
                : { loading: false, error: null, notice: 'No pantries are assigned to your account yet. Ask an admin to assign you.' },
            });
          }
        } catch (err) {
          set({ apiStatus: { loading: false, error: normalizeApiError(err).message, notice: null } });
        }
        })().finally(() => {
          refreshInFlight = null;
        });
        return refreshInFlight;
      },

      loadPantryCatalogue: async (pantryId) => {
        if (!API_MODE) return;
        try {
          const [catalogue, offers] = await Promise.all([
            backend2Api.pantryCatalogue(pantryId),
            backend2Api.pantryOffers(pantryId),
          ]);
          // One pantry at a time: prices are pantry-specific.
          set({ products: catalogue.products, inventory: catalogue.inventory, offers });
        } catch (err) {
          set({ apiStatus: { loading: false, error: normalizeApiError(err).message, notice: null } });
        }
      },

      loginStudent: (email, password) => {
        const res = authService.authenticateStudent(email, password, get().students);
        if (!res.success || !res.data) {
          return { success: false, message: res.message || 'Login failed' };
        }
        const student = res.data;
        const firstUniPantry = get().pantries.find(
          (p) => p.universityId === student.universityId && p.status === 'open'
        );
        const currentCart = get().cart;
        const cartPantry = get().pantries.find((p) => p.id === currentCart[0]?.pantryId);
        const shouldClearCart =
          !cartPantry || cartPantry.universityId !== student.universityId;

        set({
          activeRole: 'student',
          currentStudentId: student.id,
          selectedPantryId: firstUniPantry?.id ?? null,
          cart: shouldClearCart ? [] : currentCart,
          appliedPromoCode: shouldClearCart ? '' : get().appliedPromoCode,
        });
        return { success: true, message: res.message || 'Signed in' };
      },

      registerStudent: (payload) => {
        const res = authService.registerStudent(
          payload,
          get().students,
          authService.getUniversities()
        );
        if (!res.success || !res.data) {
          return { success: false, message: res.message || 'Registration failed' };
        }
        const newStudent = res.data;
        const firstUniPantry = get().pantries.find(
          (p) => p.universityId === newStudent.universityId && p.status === 'open'
        );
        set((state) => ({
          students: [newStudent, ...state.students],
          activeRole: 'student',
          currentStudentId: newStudent.id,
          selectedPantryId: firstUniPantry?.id ?? null,
          cart: [],
          appliedPromoCode: '',
        }));
        return { success: true, message: res.message || 'Registered' };
      },

      loginAttendant: (email, pantryId) => {
        const pantry = get().pantries.find((p) => p.id === pantryId);
        set({
          activeRole: 'attendant',
          attendantAccount: {
            ...DEMO_ATTENDANT,
            email: email.trim() || DEMO_ATTENDANT.email,
            name: pantry?.attendantName || DEMO_ATTENDANT.name,
            assignedPantryId: pantryId,
          },
        });
      },

      loginAdmin: (email) => {
        set({
          activeRole: 'admin',
          adminAccount: {
            ...DEMO_ADMIN,
            email: email.trim() || DEMO_ADMIN.email,
          },
        });
      },

      logout: () => {
        if (API_MODE) {
          authApi.logout();
          set({
            activeRole: null,
            attendantAccount: null,
            adminAccount: null,
            ...initialData,
            cart: [],
            appliedPromoCode: '',
          });
          return;
        }
        set({ activeRole: null });
      },

      switchDemoRole: (role) => {
        // Demo shortcut only: with a real backend, roles come from signing in.
        if (API_MODE) return;
        if (role === 'student') {
          const current =
            get().students.find((s) => s.id === get().currentStudentId) || get().students[0];
          const firstUniPantry = get().pantries.find(
            (p) => p.universityId === current.universityId && p.status === 'open'
          );
          const selected = get().pantries.find((p) => p.id === get().selectedPantryId);
          const validSelectedId =
            selected && selected.universityId === current.universityId && selected.status === 'open'
              ? selected.id
              : firstUniPantry?.id || null;

          set({
            activeRole: 'student',
            currentStudentId: current.id,
            selectedPantryId: validSelectedId,
          });
        } else if (role === 'attendant') {
          const openPantries = get().pantries.filter((p) => p.status !== 'maintenance');
          const existing = get().attendantAccount;
          set({
            activeRole: 'attendant',
            attendantAccount: existing || {
              ...DEMO_ATTENDANT,
              assignedPantryId: openPantries[0]?.id || DEMO_ATTENDANT.assignedPantryId,
            },
          });
        } else {
          set({
            activeRole: 'admin',
            adminAccount: get().adminAccount || DEMO_ADMIN,
          });
        }
      },

      selectStudentDemoAccount: (studentId) => {
        if (API_MODE) return;
        const student = get().students.find((s) => s.id === studentId);
        if (!student) return;
        const firstUniPantry = get().pantries.find(
          (p) => p.universityId === student.universityId && p.status === 'open'
        );
        set({
          activeRole: 'student',
          currentStudentId: student.id,
          selectedPantryId: firstUniPantry?.id ?? null,
          cart: [],
          appliedPromoCode: '',
        });
      },

      submitVerification: (payload) => {
        const studentId = get().currentStudentId;
        if (!studentId) return;
        set((state) => ({
          idCardPreviews: payload.idCardPreviewUrl
            ? { ...state.idCardPreviews, [studentId]: payload.idCardPreviewUrl }
            : state.idCardPreviews,
          students: state.students.map((s) => {
            if (s.id !== studentId) return s;
            const nextStatus = payload.simulateStatus ?? 'pending';
            return {
              ...s,
              institutionalEmailVerified:
                payload.institutionalEmailVerified ?? s.institutionalEmailVerified,
              idCardFileName: payload.idCardFileName ?? s.idCardFileName,
              verificationStatus: nextStatus,
              rejectionReason:
                nextStatus === 'rejected'
                  ? payload.rejectionReason ||
                    'Student ID photo could not be matched with university registry. Please retry with a clear ID card.'
                  : undefined,
            };
          }),
        }));
      },

      retryVerification: () => {
        const studentId = get().currentStudentId;
        if (!studentId) return;
        set((state) => ({
          students: state.students.map((s) =>
            s.id === studentId
              ? { ...s, verificationStatus: 'pending', rejectionReason: undefined }
              : s
          ),
        }));
      },

      selectPantry: (pantryId) => {
        const currentCart = get().cart;
        const hasDifferentPantryItems =
          currentCart.length > 0 && currentCart[0].pantryId !== pantryId;
        const changed = get().selectedPantryId !== pantryId;
        set({
          selectedPantryId: pantryId,
          cart: hasDifferentPantryItems ? [] : currentCart,
          appliedPromoCode: hasDifferentPantryItems ? '' : get().appliedPromoCode,
        });
        if (API_MODE && changed) void get().loadPantryCatalogue(pantryId);
      },

      addToCart: (productId, pantryId) => {
        const state = get();
        const student = state.students.find((s) => s.id === state.currentStudentId);
        if (!student || student.verificationStatus !== 'verified') {
          return { ok: false, message: 'Only verified students can add items to cart.' };
        }
        const pantry = state.pantries.find((p) => p.id === pantryId);
        if (!pantry || pantry.status !== 'open') {
          return { ok: false, message: 'This pantry is currently unavailable.' };
        }
        if (pantry.universityId !== student.universityId) {
          return { ok: false, message: 'You can only shop from pantries at your university.' };
        }
        const product = state.products.find((p) => p.id === productId);
        if (!product || !product.isActive) {
          return { ok: false, message: 'Product is not available.' };
        }
        const inv = state.inventory.find(
          (i) => i.pantryId === pantryId && i.productId === productId
        );
        if (!inv || inv.availableQty <= 0) {
          return { ok: false, message: 'This item is out of stock at this pantry.' };
        }
        if (isProductExpired(inv.expiryDate)) {
          return { ok: false, message: 'Expired items cannot be purchased.' };
        }

        const baseCart =
          state.cart.length > 0 && state.cart[0].pantryId !== pantryId ? [] : state.cart;
        const existing = baseCart.find((c) => c.productId === productId);
        const nextQty = (existing?.quantity ?? 0) + 1;

        if (nextQty > inv.availableQty) {
          return {
            ok: false,
            message: `Only ${inv.availableQty} unit(s) available in pantry stock.`,
          };
        }

        const updatedCart = existing
          ? baseCart.map((c) => (c.productId === productId ? { ...c, quantity: nextQty } : c))
          : [...baseCart, { productId, pantryId, quantity: 1 }];

        set({
          selectedPantryId: pantryId,
          cart: updatedCart,
        });
        return { ok: true };
      },

      updateCartQuantity: (productId, quantity) => {
        const state = get();
        if (quantity <= 0) {
          set({ cart: state.cart.filter((c) => c.productId !== productId) });
          return { ok: true };
        }
        const item = state.cart.find((c) => c.productId === productId);
        if (!item) return { ok: false, message: 'Item not found in cart.' };
        const product = state.products.find((p) => p.id === productId);
        if (!product || !product.isActive) {
          return { ok: false, message: 'Product is no longer active.' };
        }
        const inv = state.inventory.find(
          (i) => i.pantryId === item.pantryId && i.productId === productId
        );
        if (!inv || inv.availableQty <= 0 || isProductExpired(inv.expiryDate)) {
          return { ok: false, message: 'Item is no longer purchasable.' };
        }
        if (quantity > inv.availableQty) {
          return {
            ok: false,
            message: `Maximum ${inv.availableQty} unit(s) available at this pantry.`,
          };
        }
        set({
          cart: state.cart.map((c) =>
            c.productId === productId ? { ...c, quantity } : c
          ),
        });
        return { ok: true };
      },

      removeFromCart: (productId) => {
        set((state) => ({
          cart: state.cart.filter((c) => c.productId !== productId),
        }));
      },

      clearCart: () => {
        set({ cart: [], appliedPromoCode: '' });
      },

      setPromoCode: (code) => {
        set({ appliedPromoCode: code.trim().toUpperCase() });
      },

      placeSimulatedOrder: ({ paymentMethod, simulateSuccess, idempotencyKey }) => {
        const state = get();

        // Check idempotency key first to guarantee repeated submissions never double-charge or duplicate orders
        if (idempotencyKey) {
          const existingDuplicate = state.orders.find(
            (o) => o.idempotencyKey && o.idempotencyKey === idempotencyKey
          );
          if (existingDuplicate) {
            return {
              success: true,
              order: existingDuplicate,
              message: 'Duplicate checkout request prevented. Showing your existing order.',
              transactionId: existingDuplicate.transactionId,
            };
          }
        }

        const student = state.students.find((s) => s.id === state.currentStudentId);
        if (!student || student.verificationStatus !== 'verified') {
          return {
            success: false,
            order: null,
            message: 'Student verification is required before placing an order.',
            transactionId: 'N/A',
          };
        }
        const pantryId = state.cart[0]?.pantryId || state.selectedPantryId;
        const pantry = state.pantries.find((p) => p.id === pantryId);
        if (!pantry || pantry.status !== 'open') {
          return {
            success: false,
            order: null,
            message: 'Selected pantry is not open for orders.',
            transactionId: 'N/A',
          };
        }
        if (pantry.universityId !== student.universityId) {
          return {
            success: false,
            order: null,
            message: 'You cannot place an order for another university pantry.',
            transactionId: 'N/A',
          };
        }
        const invCheck = orderService.validateCartAgainstInventory(
          state.cart,
          pantry.id,
          state.products,
          state.inventory
        );
        if (!invCheck.success) {
          return {
            success: false,
            order: null,
            message: invCheck.message || 'Inventory validation failed.',
            transactionId: 'N/A',
          };
        }

        const totals = orderService.calculateCartTotals(
          state.cart,
          state.products,
          state.offers,
          state.appliedPromoCode
        );

        const result = orderService.createSimulatedOrder({
          student,
          pantry,
          totals,
          paymentMethod,
          simulateSuccess,
          existingOrders: state.orders,
          idempotencyKey,
        });

        // Business rule: Failed payment must NOT permanently deduct inventory
        if (!result.success || !result.data.order) {
          return {
            success: false,
            order: null,
            message: result.message || 'Payment failed.',
            transactionId: result.data.transactionId,
          };
        }

        const createdOrder = result.data.order;

        // Deduct ONLY the ordered pantry's inventory on confirmed payment
        const updatedInventory = state.inventory.map((inv) => {
          if (inv.pantryId !== pantry.id) return inv;
          const ordered = state.cart.find((c) => c.productId === inv.productId);
          if (!ordered) return inv;
          return {
            ...inv,
            availableQty: Math.max(0, inv.availableQty - ordered.quantity),
          };
        });

        set({
          inventory: updatedInventory,
          orders: [createdOrder, ...state.orders],
          cart: [],
          appliedPromoCode: '',
        });

        return {
          success: true,
          order: createdOrder,
          message: result.message || 'Order placed!',
          transactionId: result.data.transactionId,
        };
      },

      placeApiOrder: async ({ paymentMethod, simulateSuccess, idempotencyKey }) => {
        const state = get();
        const pantryId = state.cart[0]?.pantryId;
        const fail = (message: string, transactionId = '') => ({ success: false, order: null, message, transactionId });
        if (!pantryId || state.cart.length === 0) return fail('Your cart is empty.');
        try {
          const placed = await ordersApi.placeOrder({
            pantryId,
            items: state.cart.map((c) => ({ productId: c.productId, quantity: c.quantity })),
            promoCode: state.appliedPromoCode || undefined,
            idempotencyKey,
          });
          let view = placed;
          if (placed.status === 'expired' || placed.status === 'cancelled') {
            return fail('This checkout timed out and the items were released. Go back to your cart and try again.');
          }
          if (placed.status === 'pending') {
            const paid = await ordersApi.payDemo(String(placed.order_id), paymentMethod, simulateSuccess);
            view = paid.order;
            if (paid.payment.status !== 'success') {
              return fail(
                `${paid.payment.failure_reason || 'Payment failed'}. Your items stay reserved for a few minutes: you can try again.`,
                paid.payment.transaction_id ?? '',
              );
            }
          }
          const order = toOrder(view, state.products, { studentId: state.currentStudentId ?? '' });
          set((s) => ({
            orders: [order, ...s.orders.filter((o) => o.id !== order.id)],
            cart: [],
            appliedPromoCode: '',
          }));
          void get().loadPantryCatalogue(pantryId); // stock levels changed
          return { success: true, order, message: 'Order placed!', transactionId: order.transactionId };
        } catch (err) {
          return fail(normalizeApiError(err).message);
        }
      },

      loadOrderReceipt: async (orderId) => {
        if (!API_MODE) return true;
        try {
          const view = await ordersApi.myOrder(orderId);
          // Unpaid orders have no receipt yet.
          const receipt = view.receipt_number ? await ordersApi.receipt(orderId) : null;
          const order = toOrder(view, get().products, {
            studentId: get().currentStudentId ?? '',
            ...(receipt ? { receiptCode: receipt.receipt_number, qrPayload: receipt.qr_payload ?? '' } : {}),
          });
          set((s) => ({ orders: [order, ...s.orders.filter((o) => o.id !== order.id)] }));
          return true;
        } catch (err) {
          set({ apiStatus: { loading: false, error: normalizeApiError(err).message, notice: null } });
          return false;
        }
      },

      lookupReceipt: async (code, pantryId) => {
        try {
          const order = toOrder(await ordersApi.lookup(code, pantryId), get().products);
          return { success: true, message: '', order };
        } catch (err) {
          return { success: false, message: normalizeApiError(err).message };
        }
      },

      markOrderReady: async (orderId) =>
        runApi(() => ordersApi.markReady(orderId), `Order ${orderId} is ready for pickup.`),

      confirmPickup: async (code, pantryId) => {
        try {
          const order = toOrder(await ordersApi.pickup(code, pantryId), get().products);
          set((s) => ({ orders: [order, ...s.orders.filter((o) => o.id !== order.id)] }));
          void get().refreshFromApi(); // shelf stock changed
          return { success: true, message: `Order ${order.id} (${order.receiptCode}) handed over to ${order.studentName}.`, order };
        } catch (err) {
          return { success: false, message: normalizeApiError(err).message };
        }
      },

      setAttendantPantry: (pantryId) => {
        const pantry = get().pantries.find((p) => p.id === pantryId);
        set((state) => ({
          attendantAccount: state.attendantAccount
            ? {
                ...state.attendantAccount,
                assignedPantryId: pantryId,
                name: pantry?.attendantName || state.attendantAccount.name,
              }
            : { ...DEMO_ATTENDANT, assignedPantryId: pantryId },
        }));
      },

      confirmOrderCollection: (orderId) => {
        const state = get();
        const order = state.orders.find((o) => o.id === orderId);
        if (!order) {
          return { success: false, message: 'Order record not found.' };
        }
        if (order.collectionStatus === 'collected') {
          return {
            success: false,
            message: 'This order has already been collected and cannot be redeemed again.',
          };
        }
        if (order.paymentStatus !== 'paid') {
          return { success: false, message: 'Cannot hand over an unpaid order.' };
        }
        if (order.collectionStatus === 'cancelled') {
          return { success: false, message: 'Cancelled orders cannot be handed over.' };
        }
        const assignedPantryId = state.attendantAccount?.assignedPantryId;
        if (assignedPantryId && order.pantryId !== assignedPantryId) {
          return { success: false, message: 'This receipt belongs to a different pantry.' };
        }

        const attendantName = state.attendantAccount?.name || DEMO_ATTENDANT.name;
        const collectedAt = new Date().toISOString();
        let updatedOrder: Order | undefined;

        set({
          orders: state.orders.map((o) => {
            if (o.id !== orderId) return o;
            updatedOrder = {
              ...o,
              collectionStatus: 'collected',
              collectedAt,
              collectedBy: attendantName,
            };
            return updatedOrder;
          }),
        });

        return {
          success: true,
          message: `Order ${order.id} marked as Collected.`,
          order: updatedOrder,
        };
      },

      addProduct: async (productData, initialStock = 20) => {
        if (API_MODE) {
          return runApi(async () => {
            const created = await backend2Api.createProduct(productData);
            const productId = String(created.product_id);
            // Same as the demo: start selling it in every open pantry.
            const openPantries = get().pantries.filter((p) => p.status === 'open');
            for (const pantry of openPantries) {
              await backend2Api.addProductToPantry({
                pantryId: pantry.id,
                productId,
                sellingPrice: productData.sellingPrice,
                reorderLevel: 8,
                initialQuantity: Math.max(0, initialStock),
                expiryDate: initialStock > 0 ? ymdInDays(90) : null,
              });
            }
          }, `${productData.name} added.`);
        }
        const newProduct: Product = {
          ...productData,
          id: `prod-${Date.now().toString(36)}`,
        };
        const openPantries = get().pantries.filter((p) => p.status !== 'maintenance');
        const expiryYmd = ymdInDays(90);

        const newInvRows: PantryInventoryItem[] = openPantries.map((p) => ({
          id: `inv-${p.id}-${newProduct.id}`,
          pantryId: p.id,
          productId: newProduct.id,
          availableQty: Math.max(0, initialStock),
          reservedQty: 0,
          reorderThreshold: 8,
          expiryDate: expiryYmd,
        }));

        set((state) => ({
          products: [newProduct, ...state.products],
          inventory: [...state.inventory, ...newInvRows],
        }));
        return true;
      },

      updateProduct: async (productId, updates) => {
        if (API_MODE) {
          return runApi(async () => {
            const { sellingPrice, ...rest } = updates;
            const hasProductFields = ['name', 'description', 'category', 'imageUrl', 'isActive'].some(
              (key) => key in rest
            );
            if (hasProductFields) await backend2Api.updateProduct(productId, rest);
            const current = get().products.find((p) => p.id === productId);
            if (sellingPrice !== undefined && sellingPrice !== current?.sellingPrice) {
              // Price lives on each pantry's stock row; the demo keeps one price per product.
              for (const row of get().inventory.filter((i) => i.productId === productId)) {
                await backend2Api.updateInventory(row.id, { selling_price: sellingPrice });
              }
            }
          });
        }
        set((state) => ({
          products: state.products.map((p) =>
            p.id === productId ? { ...p, ...updates } : p
          ),
          // If product is deactivated, remove it from active shopping cart
          cart:
            updates.isActive === false
              ? state.cart.filter((c) => c.productId !== productId)
              : state.cart,
        }));
        return true;
      },

      deleteProduct: async (productId) => {
        if (API_MODE) {
          // The server never hard-deletes products (old orders point at them); it deactivates.
          return runApi(() => backend2Api.deactivateProduct(productId), 'Product deactivated.');
        }
        set((state) => ({
          products: state.products.filter((p) => p.id !== productId),
          inventory: state.inventory.filter((i) => i.productId !== productId),
          cart: state.cart.filter((c) => c.productId !== productId),
        }));
        return true;
      },

      updateInventoryItem: async (inventoryId, updates) => {
        if (API_MODE) {
          const row = inventoryRow(inventoryId);
          if (!row) return false;
          return runApi(async () => {
            if (updates.reorderThreshold !== undefined && updates.reorderThreshold !== row.reorderThreshold) {
              await backend2Api.updateInventory(inventoryId, { reorder_level: Math.max(0, updates.reorderThreshold) });
            }
            if (updates.availableQty !== undefined && updates.availableQty !== row.availableQty) {
              // "Available" is what students can buy. The shelf also holds reserved and expired units,
              // so record a physical count: the server logs the difference as a reconciliation.
              const counted = Math.max(0, updates.availableQty) + row.reservedQty + (row.expiredQty ?? 0);
              await backend2Api.reconcile(inventoryId, counted, 'Stock count entered on the admin inventory screen');
            }
            // Expiry dates belong to batches and are set when stock comes in (restock / fresh batch).
          }, 'Inventory updated.');
        }
        set((state) => ({
          inventory: state.inventory.map((inv) => {
            if (inv.id !== inventoryId) return inv;
            return {
              ...inv,
              ...updates,
              availableQty:
                updates.availableQty !== undefined
                  ? Math.max(0, Math.floor(Number.isFinite(updates.availableQty) ? updates.availableQty : 0))
                  : inv.availableQty,
              reservedQty:
                updates.reservedQty !== undefined
                  ? Math.max(0, Math.floor(Number.isFinite(updates.reservedQty) ? updates.reservedQty : 0))
                  : inv.reservedQty,
              reorderThreshold:
                updates.reorderThreshold !== undefined
                  ? Math.max(1, updates.reorderThreshold)
                  : inv.reorderThreshold,
            };
          }),
        }));
        return true;
      },

      restockInventory: async (inventoryId, quantity) => {
        if (API_MODE) {
          return runApi(
            () => backend2Api.stockIn(inventoryId, quantity, ymdInDays(90), 'Quick restock from admin inventory screen'),
            `Received ${quantity} units (new batch, expires ${ymdInDays(90)}).`
          );
        }
        const row = inventoryRow(inventoryId);
        if (!row) return false;
        return get().updateInventoryItem(inventoryId, {
          availableQty: row.availableQty + quantity,
          discrepancyCount: 0,
          discrepancyNote: undefined,
        });
      },

      replaceExpiredBatch: async (inventoryId) => {
        if (API_MODE) {
          return runApi(async () => {
            await backend2Api.writeOffExpired(inventoryId);
            await backend2Api.stockIn(inventoryId, 20, ymdInDays(60), 'Fresh batch replacing expired stock');
          }, 'Expired stock written off and a fresh batch of 20 received.');
        }
        return get().updateInventoryItem(inventoryId, {
          expiryDate: ymdInDays(60),
          availableQty: 20,
          discrepancyCount: 0,
          discrepancyNote: undefined,
        });
      },

      addPantry: async (pantryData) => {
        if (API_MODE) {
          return runApi(() => backend2Api.createPantry(pantryData), `${pantryData.name} created.`);
        }
        const newPantry: Pantry = {
          ...pantryData,
          id: `pantry-${Date.now().toString(36)}`,
          qrValue: encodePantryQr(pantryData.code),
        };
        const defaultRows =
          newPantry.status !== 'maintenance'
            ? pantryService.createDefaultInventoryForPantry(
                newPantry.id,
                get().products,
                get().inventory
              )
            : [];
        set((state) => ({
          pantries: [...state.pantries, newPantry],
          inventory: [...state.inventory, ...defaultRows],
        }));
        return true;
      },

      updatePantry: async (pantryId, updates) => {
        if (API_MODE) {
          return runApi(() => backend2Api.updatePantry(pantryId, updates));
        }
        set((state) => {
          const updatedPantries = state.pantries.map((p) => {
            if (p.id !== pantryId) return p;
            const nextCode = updates.code ?? p.code;
            return {
              ...p,
              ...updates,
              qrValue: encodePantryQr(nextCode),
            };
          });

          const updatedPantry = updatedPantries.find((p) => p.id === pantryId);
          const missingRows =
            updatedPantry && updatedPantry.status === 'open'
              ? pantryService.createDefaultInventoryForPantry(
                  pantryId,
                  state.products,
                  state.inventory
                )
              : [];

          // If a pantry is closed/maintenance, clear any cart tied to that pantry
          const cartShouldClear =
            updates.status &&
            updates.status !== 'open' &&
            state.cart[0]?.pantryId === pantryId;

          return {
            pantries: updatedPantries,
            inventory: [...state.inventory, ...missingRows],
            cart: cartShouldClear ? [] : state.cart,
          };
        });
        return true;
      },

      deletePantry: async (pantryId) => {
        if (API_MODE) {
          // The server deactivates pantries instead of deleting them (orders and stock history remain).
          return runApi(() => backend2Api.deactivatePantry(pantryId), 'Pantry deactivated.');
        }
        set((state) => {
          const pantries = state.pantries.filter((pantry) => pantry.id !== pantryId);
          const fallbackPantry = pantries.find((pantry) => pantry.status === 'open') ?? pantries[0];
          const cartUsesPantry = state.cart.some((item) => item.pantryId === pantryId);
          return {
            pantries,
            inventory: state.inventory.filter((item) => item.pantryId !== pantryId),
            selectedPantryId: state.selectedPantryId === pantryId ? fallbackPantry?.id ?? null : state.selectedPantryId,
            cart: cartUsesPantry ? [] : state.cart,
            appliedPromoCode: cartUsesPantry ? '' : state.appliedPromoCode,
            attendantAccount: state.attendantAccount?.assignedPantryId === pantryId
              ? { ...state.attendantAccount, assignedPantryId: fallbackPantry?.id ?? DEMO_ATTENDANT.assignedPantryId }
              : state.attendantAccount,
          };
        });
        return true;
      },

      addOffer: async (offerData) => {
        if (API_MODE) {
          return runApi(() => backend2Api.createOffer(offerData), `Offer ${offerData.code} created.`);
        }
        const newOffer: Offer = {
          ...offerData,
          id: `off-${Date.now().toString(36)}`,
          code: offerData.code.trim().toUpperCase(),
        };
        set((state) => ({ offers: [newOffer, ...state.offers] }));
        return true;
      },

      updateOffer: async (offerId, updates) => {
        if (API_MODE) {
          return runApi(() => backend2Api.updateOffer(offerId, updates));
        }
        set((state) => ({
          offers: state.offers.map((o) =>
            o.id === offerId ? { ...o, ...updates } : o
          ),
        }));
        return true;
      },

      deleteOffer: async (offerId) => {
        if (API_MODE) {
          return runApi(() => backend2Api.deactivateOffer(offerId), 'Offer deactivated.');
        }
        set((state) => ({
          offers: state.offers.filter((o) => o.id !== offerId),
        }));
        return true;
      },

      resetDemoState: () => {
        if (API_MODE) return; // server data is never reset from the browser
        localStorage.removeItem('swiggy-campus-pantry-storage');
        authService.resetMockCredentials();
        set({
          activeRole: null,
          currentStudentId: INITIAL_STUDENTS[0].id,
          attendantAccount: null,
          adminAccount: null,
          idCardPreviews: {},
          students: INITIAL_STUDENTS,
          pantries: INITIAL_PANTRIES,
          products: INITIAL_PRODUCTS,
          inventory: INITIAL_INVENTORY,
          orders: INITIAL_ORDERS,
          offers: INITIAL_OFFERS,
          selectedPantryId: INITIAL_PANTRIES[0].id,
          cart: [],
          appliedPromoCode: '',
        });
      },
      };
    },
    {
      // API mode uses its own key and saves nothing: data comes from the server and the
      // token lives in memory, so a reload starts signed out instead of half signed in.
      name: API_MODE ? 'swiggy-campus-pantry-api' : 'swiggy-campus-pantry-storage',
      // Never persist sensitive documents (idCardPreviews) or passwords to localStorage
      partialize: (state) =>
        API_MODE
          ? {}
          : {
              activeRole: state.activeRole,
              currentStudentId: state.currentStudentId,
              attendantAccount: state.attendantAccount,
              adminAccount: state.adminAccount,
              students: state.students,
              pantries: state.pantries,
              products: state.products,
              inventory: state.inventory,
              orders: state.orders,
              offers: state.offers,
              selectedPantryId: state.selectedPantryId,
              cart: state.cart,
              appliedPromoCode: state.appliedPromoCode,
            },
    }
  )
);

// A 401 from the server means the token expired or was rejected: sign out cleanly.
apiSession.setUnauthorizedHandler(() => {
  useAppStore.getState().logout();
  useAppStore.setState({
    apiStatus: { loading: false, error: 'Your session has expired. Please sign in again.', notice: null },
  });
});
