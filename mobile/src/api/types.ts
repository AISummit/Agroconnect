/**
 * API types mirroring backend/app/schemas/*.py and docs/BUILD_CONTRACT.md.
 * Everything the server may omit is optional: list endpoints return partial
 * records, so screens must handle missing values instead of assuming them.
 */

export interface PageMeta {
  page: number;
  per_page: number;
  total: number;
  pages: number;
  has_next: boolean;
  has_prev: boolean;
}

export interface Page<T> {
  items: T[];
  meta: PageMeta;
  filters?: Record<string, unknown>;
}

export interface ApiErrorEnvelope {
  error: {
    code: string;
    message: string;
    details?: unknown;
    request_id?: string | null;
  };
}

export type Role =
  | "farmer"
  | "cooperative_manager"
  | "buyer"
  | "wholesaler"
  | "retailer"
  | "restaurant"
  | "transporter"
  | "storage_provider"
  | "admin"
  | "support_officer"
  | (string & {});

export interface User {
  id: string;
  email?: string | null;
  phone?: string | null;
  full_name: string;
  role: Role;
  is_active?: boolean;
  is_verified?: boolean;
  verification_status?: string;
  mfa_enabled?: boolean;
  locale?: string;
  state?: string | null;
  lga?: string | null;
  avatar_url?: string | null;
  last_login_at?: string | null;
  created_at?: string | null;
  preferences?: Record<string, unknown>;
}

export interface AuthTokens {
  access_token: string;
  refresh_token: string;
  token_type?: string;
  expires_at?: string;
  refresh_expires_at?: string | null;
}

export interface LoginResponse extends AuthTokens {
  user: User;
}

export interface UserPreferences {
  language: "en" | "yo" | "ha" | "ig" | string;
  notification_flags: {
    orders: boolean;
    matches: boolean;
    market: boolean;
    alerts: boolean;
    whatsapp: boolean;
    sms: "none" | "critical" | "all";
    email: boolean;
    push: boolean;
  };
  low_data_mode: boolean;
  timezone?: string | null;
  supported_languages?: string[];
  extra: Record<string, unknown>;
}

export interface PreferencesUpdate {
  language?: "en" | "yo" | "ha" | "ig";
  low_data_mode?: boolean;
  notification_flags?: Partial<UserPreferences["notification_flags"]>;
  extra?: Record<string, unknown>;
}

export interface Crop {
  id: string;
  name: string;
  category: string;
  default_unit: string;
  is_active?: boolean;
}

export interface ListingFiltersMeta {
  crops: { id: string; name: string; category: string; default_unit: string }[];
  categories: string[];
  grades: string[];
  grade_labels: Record<string, string>;
  states: string[];
  lgas: string[];
  units: string[];
  sort_options: string[];
  statuses: string[];
  sellable_statuses: string[];
  price_range_ngn?: { min: number; max: number; basis: string };
}

/** ProduceListing as serialised by app/schemas/listings.py::ListingOut. */
export interface Listing {
  id: string;
  reference: string;
  farmer_id: string;
  farm_id?: string | null;
  cooperative_id?: string | null;
  crop_id: string;
  crop_name: string;
  crop_variety?: string | null;
  quantity: number;
  unit: string;
  quantity_kg: number;
  quantity_reserved: number;
  available_kg?: number;
  unit_price?: number | null;
  price_per_kg?: number | null;
  currency?: string;
  quality_grade?: string | null;
  harvest_date?: string | null;
  available_from?: string | null;
  available_until?: string | null;
  expires_at?: string | null;
  status: string;
  description?: string | null;
  photos?: { id?: string; url: string; content_type?: string | null; size_bytes?: number | null }[];
  primary_photo_url?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  state?: string | null;
  lga?: string | null;
  source_channel?: string;
  views?: number;
  moderation_note?: string | null;
  risk_flags?: string[];
  is_demo?: boolean;
  created_at?: string | null;
  updated_at?: string | null;
  distance_km?: number | null;
  farmer_name?: string | null;
  farmer_verified?: boolean | null;
}

/** app/schemas/listings.py::ListingCreate */
export interface ListingCreatePayload {
  crop_id: string;
  crop_variety?: string;
  quantity: number;
  unit: string;
  unit_price?: number;
  quality_grade?: string;
  harvest_date?: string;
  available_from?: string;
  available_until?: string;
  description?: string;
  latitude?: number;
  longitude?: number;
  state?: string;
  lga?: string;
  publish: boolean;
  source_channel?: "web" | "whatsapp" | "voice" | "sms" | "ussd" | "seed";
}

export type ListingUpdatePayload = Partial<
  Omit<ListingCreatePayload, "crop_id" | "publish" | "source_channel">
> & { status?: string };

/** app/schemas/demand.py::DemandOut */
export interface DemandRequest {
  id: string;
  reference: string;
  buyer_id: string;
  crop_id: string;
  crop_name: string;
  crop_variety?: string | null;
  quantity: number;
  unit: string;
  quantity_kg: number;
  quantity_fulfilled_kg?: number;
  quantity_remaining_kg?: number;
  quality_grade_min?: string | null;
  max_unit_price?: number | null;
  budget_min?: number | null;
  budget_max?: number | null;
  currency?: string;
  delivery_address?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  state?: string | null;
  lga?: string | null;
  required_by?: string | null;
  is_recurring?: boolean;
  recurrence_rule?: string | null;
  next_occurrence?: string | null;
  status: string;
  notes?: string | null;
  is_demo?: boolean;
  expires_at?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  buyer_name?: string | null;
  matches_count?: number | null;
}

/** app/services/orders.py::order_summary (GET /orders items). */
export interface OrderSummary {
  id: string;
  order_number: string;
  status: string;
  payment_status: string;
  listing_id?: string | null;
  demand_id?: string | null;
  quote_id?: string | null;
  buyer?: { id: string; name: string | null } | null;
  farmer?: { id: string; name: string | null } | null;
  crop_id?: string | null;
  crop_name?: string | null;
  quantity?: number;
  unit?: string;
  quantity_kg?: number;
  unit_price?: number;
  subtotal?: number;
  logistics_fee?: number;
  platform_fee?: number;
  total_amount?: number;
  currency?: string;
  delivery_address?: string | null;
  required_by?: string | null;
  is_demo?: boolean;
  created_at?: string | null;
  updated_at?: string | null;
  allowed_transitions?: string[];
  meta?: Record<string, unknown>;
}

/** app/models.py::Notification, flattened for the list endpoint. */
export interface AppNotification {
  id: string;
  channel?: string;
  category?: string;
  template?: string | null;
  title: string;
  body: string;
  payload?: Record<string, unknown>;
  status?: string;
  read_at?: string | null;
  created_at?: string | null;
  sent_at?: string | null;
}

export interface UnreadCount {
  unread: number;
}

export interface ImageUploadResult {
  url: string;
  content_type: string;
  size_bytes: number;
  storage?: string;
  max_bytes?: number;
  allowed_types?: string[];
}

export interface ListingImage {
  id: string;
  listing_id: string;
  url: string;
  content_type?: string | null;
  size_bytes?: number | null;
  created_at?: string | null;
}

/** Raw (unparsed) dashboard payload: the analytics router may evolve. */
export type DashboardPayload = Record<string, unknown>;

export interface HealthResponse {
  status?: string;
  [key: string]: unknown;
}
