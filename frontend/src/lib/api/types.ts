/**
 * API types for AGROCONNECT AI.
 * Field names mirror backend/app/models.py and docs/BUILD_CONTRACT.md.
 * Optional fields are optional because the API returns partial records in
 * list endpoints; never assume a value is present.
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
  | "support_officer";

export interface User {
  id: string;
  email?: string | null;
  phone?: string | null;
  full_name: string;
  role: Role | string;
  is_active?: boolean;
  is_verified?: boolean;
  verification_status?: "pending" | "verified" | "rejected" | string;
  mfa_enabled?: boolean;
  locale?: string;
  state?: string | null;
  lga?: string | null;
  avatar_url?: string | null;
  last_login_at?: string | null;
  created_at?: string;
  preferences?: Record<string, unknown>;
}

export interface AuthTokens {
  access_token: string;
  refresh_token: string;
  token_type?: string;
  expires_at?: string;
}

export interface LoginResponse extends AuthTokens {
  user: User;
}

export interface RegisterPayload {
  role: Role;
  full_name: string;
  email: string;
  phone?: string;
  password: string;
  state?: string;
  lga?: string;
}

export interface Crop {
  id: string;
  name: string;
  category: string;
  default_unit: string;
  default_shelf_life_days: number;
  perishability_hours: number;
  grade_scale?: string[];
  season_months?: number[];
  description?: string | null;
  is_active?: boolean;
}

export interface Unit {
  id?: string;
  code: string;
  label: string;
  category: string;
  kilograms: number;
  is_standard?: boolean;
}

export interface ListingFiltersMeta {
  crops?: Crop[];
  grades?: string[];
  states?: string[];
  units?: Unit[] | string[];
}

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
  quantity_kg?: number;
  quantity_reserved?: number;
  unit_price?: number | null;
  currency?: string;
  quality_grade?: string | null;
  harvest_date?: string | null;
  available_from?: string | null;
  available_until?: string | null;
  expires_at?: string | null;
  status: string;
  description?: string | null;
  photos?: string[];
  primary_photo_url?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  state?: string | null;
  lga?: string | null;
  source_channel?: string;
  views?: number;
  risk_flags?: string[];
  is_demo?: boolean;
  farmer?: FarmerSummary | null;
  farmer_name?: string | null;
  distance_km?: number | null;
  quality_assessment?: QualityAssessment | null;
  created_at?: string;
  updated_at?: string;
}

export interface FarmerSummary {
  id?: string;
  user_id?: string;
  full_name?: string;
  name?: string;
  reliability_score?: number;
  rating?: number | null;
  verification_status?: string;
  state?: string | null;
  lga?: string | null;
  total_listings?: number;
  total_completed_orders?: number;
  years_experience?: number | null;
  primary_crops?: string[];
}

export interface FarmerProfile extends FarmerSummary {
  id: string;
  user_id: string;
  cooperative_id?: string | null;
  farm_size_ha?: number | null;
  total_volume_kg?: number;
  verification_status: string;
  notes?: string | null;
  /** The API embeds the account record on `/farmers/me`. */
  user?: User | null;
}

export interface Demand {
  id: string;
  reference: string;
  buyer_id: string;
  crop_id: string;
  crop_name: string;
  crop_variety?: string | null;
  quantity: number;
  unit: string;
  quantity_kg?: number;
  quantity_fulfilled_kg?: number;
  quality_grade_min?: string | null;
  max_unit_price?: number | null;
  budget_min?: number | null;
  budget_max?: number | null;
  currency?: string;
  delivery_address?: string | null;
  state?: string | null;
  lga?: string | null;
  required_by?: string | null;
  is_recurring?: boolean;
  recurrence_rule?: string | null;
  status: string;
  notes?: string | null;
  is_demo?: boolean;
  buyer?: { id?: string; full_name?: string; business_name?: string } | null;
  buyer_name?: string | null;
  created_at?: string;
  match_count?: number;
}

export interface MatchBreakdown {
  [key: string]: number | string | null | undefined;
}

export interface Match {
  id: string;
  listing_id: string;
  demand_id: string;
  score: number;
  distance_km?: number | null;
  breakdown?: MatchBreakdown;
  explanation?: string | null;
  status: string;
  created_by?: string;
  created_at?: string;
  listing?: Listing | null;
  demand?: Demand | null;
}

export interface Quote {
  id: string;
  reference: string;
  demand_id?: string | null;
  listing_id?: string | null;
  buyer_id: string;
  farmer_id: string;
  crop_id?: string | null;
  quantity: number;
  unit: string;
  quantity_kg?: number;
  unit_price: number;
  total_amount: number;
  currency?: string;
  status: string;
  valid_until?: string | null;
  terms?: string | null;
  notes?: string | null;
  parent_quote_id?: string | null;
  answered_at?: string | null;
  created_at?: string;
  buyer?: { full_name?: string } | null;
  farmer?: { full_name?: string } | null;
  crop_name?: string | null;
  listing?: Listing | null;
  demand?: Demand | null;
}

export interface OrderItem {
  id?: string;
  crop_name: string;
  quantity: number;
  unit: string;
  unit_price: number;
  line_total: number;
  quality_grade?: string | null;
}

export interface Order {
  id: string;
  order_number: string;
  listing_id?: string | null;
  demand_id?: string | null;
  quote_id?: string | null;
  buyer_id: string;
  farmer_id: string;
  crop_id?: string | null;
  crop_name: string;
  quantity: number;
  unit: string;
  quantity_kg?: number;
  unit_price: number;
  subtotal: number;
  logistics_fee: number;
  platform_fee: number;
  total_amount: number;
  currency?: string;
  status: string;
  payment_status: string;
  delivery_address?: string | null;
  required_by?: string | null;
  is_demo?: boolean;
  reserved_at?: string | null;
  paid_at?: string | null;
  delivered_at?: string | null;
  completed_at?: string | null;
  cancelled_at?: string | null;
  cancel_reason?: string | null;
  meta?: Record<string, unknown>;
  created_at?: string;
  updated_at?: string;
  items?: OrderItem[];
  buyer?: { full_name?: string; id?: string } | null;
  farmer?: { full_name?: string; id?: string } | null;
  delivery?: Delivery | null;
  allowed_transitions?: string[];
}

export interface OrderTimelineEvent {
  id?: string;
  status?: string;
  label?: string;
  description?: string | null;
  actor?: string | null;
  at?: string | null;
  created_at?: string | null;
  type?: string;
}

export interface Payment {
  id: string;
  order_id: string;
  provider: string;
  reference: string;
  provider_reference?: string | null;
  amount: number;
  currency?: string;
  status: string;
  channel?: string | null;
  authorization_url?: string | null;
  idempotency_key?: string | null;
  paid_at?: string | null;
  failure_reason?: string | null;
  created_at?: string;
  updated_at?: string;
  order_number?: string | null;
}

export interface Invoice {
  order_number?: string;
  reference?: string;
  issued_at?: string;
  seller?: Record<string, unknown>;
  buyer?: Record<string, unknown>;
  items?: OrderItem[];
  subtotal?: number;
  logistics_fee?: number;
  platform_fee?: number;
  total_amount?: number;
  currency?: string;
  status?: string;
  payment_status?: string;
}

export interface Vehicle {
  id: string;
  transporter_id: string;
  plate_number: string;
  vehicle_type: string;
  capacity_kg: number;
  capacity_crates?: number | null;
  refrigerated: boolean;
  length_m?: number | null;
  is_active: boolean;
  created_at?: string;
}

export interface VehicleAvailability {
  id: string;
  vehicle_id: string;
  available_from: string;
  available_to?: string | null;
  origin_state?: string | null;
  destination_states?: string[];
  rate_per_km?: number | null;
  rate_per_trip?: number | null;
  status: string;
  created_at?: string;
  vehicle?: Vehicle | null;
}

export interface TransporterProfile {
  id: string;
  user_id: string;
  company_name: string;
  state: string;
  lga?: string | null;
  verification_status: string;
  rating?: number | null;
  completed_deliveries?: number;
  full_name?: string;
}

export interface TrackingEvent {
  status?: string;
  note?: string;
  at?: string;
  created_at?: string;
  actor?: string;
  location?: string | null;
}

export interface Delivery {
  id: string;
  order_id: string;
  transporter_id?: string | null;
  vehicle_id?: string | null;
  pickup_address?: string | null;
  dropoff_address?: string | null;
  distance_km?: number | null;
  cost?: number | null;
  currency?: string;
  cost_breakdown?: Record<string, number | string | null>;
  status: string;
  consolidation_group?: string | null;
  assigned_at?: string | null;
  picked_up_at?: string | null;
  delivered_at?: string | null;
  eta?: string | null;
  tracking?: TrackingEvent[];
  proof_url?: string | null;
  proof_notes?: string | null;
  signature_name?: string | null;
  order?: Order | null;
  order_number?: string | null;
  created_at?: string;
}

export interface LogisticsEstimate {
  distance_km?: number;
  cost?: number;
  currency?: string;
  breakdown?: Record<string, number | string | null>;
  provenance?: string[];
  rule_provenance?: string | string[];
  is_estimate?: boolean;
  notes?: string | null;
  available_vehicles?: number | null;
  availability_claimed?: boolean;
}

export interface MarketPrice {
  id?: string;
  crop_id: string;
  crop_name: string;
  market_name: string;
  state: string;
  lga?: string | null;
  unit: string;
  price_per_unit: number;
  min_price?: number | null;
  max_price?: number | null;
  currency?: string;
  source: string;
  source_url?: string | null;
  observed_at: string;
  confidence: number;
  is_demo?: boolean;
  verified?: boolean;
  stale?: boolean;
  age_hours?: number | null;
}

export interface MarketTrendPoint {
  date?: string;
  observed_at?: string;
  price?: number;
  price_per_unit?: number;
  unit?: string;
  confidence?: number;
  source?: string;
}

export interface MarketComparisonRow {
  market_name?: string;
  market?: string;
  state?: string;
  price_per_unit?: number;
  price?: number;
  unit?: string;
  observed_at?: string;
  confidence?: number;
  is_best?: boolean;
  is_worst?: boolean;
}

export interface MarketComparison {
  crop_id?: string;
  crop_name?: string;
  state?: string;
  unit?: string;
  markets?: MarketComparisonRow[];
  best?: MarketComparisonRow | null;
  worst?: MarketComparisonRow | null;
  spread?: number | null;
  spread_pct?: number | null;
  currency?: string;
}

export interface MarketRecommendation {
  crop_id?: string;
  crop_name?: string;
  grade?: string | null;
  state?: string;
  action?: string;
  recommended_price?: number | null;
  price_floor?: number | null;
  price_ceiling?: number | null;
  unit?: string;
  confidence?: number;
  rationale?: string | null;
  sources?: string[];
  provenance?: Record<string, unknown>;
  observed_at?: string | null;
  is_demo?: boolean;
}

export interface MarketSource {
  source?: string;
  name?: string;
  observations?: number;
  latest_observed_at?: string | null;
  is_demo?: boolean;
}

export interface StalenessRow {
  crop_id?: string;
  crop_name?: string;
  state?: string;
  observed_at?: string | null;
  age_hours?: number | null;
  stale?: boolean;
  threshold_hours?: number;
}

export interface Forecast {
  id: string;
  kind: string;
  crop_id?: string | null;
  crop_name?: string | null;
  state?: string | null;
  horizon_days: number;
  target_date?: string | null;
  value: number;
  unit?: string | null;
  lower_bound?: number | null;
  upper_bound?: number | null;
  confidence: number;
  model_name: string;
  model_version: string;
  metrics?: Record<string, number | string | null>;
  features?: Record<string, unknown>;
  generated_at?: string;
  is_demo?: boolean;
  notes?: string | null;
}

export interface ForecastModel {
  id?: string;
  name: string;
  version: string;
  algorithm: string;
  trained_at?: string;
  metrics?: Record<string, number | string | null>;
  is_active?: boolean;
  notes?: string | null;
}

export interface PerishabilityProfile {
  crop_id?: string;
  crop_name?: string;
  shelf_life_days?: number | null;
  perishability_hours?: number | null;
  profile_source?: string;
  anchor_at?: string | null;
  usable_until?: string | null;
  remaining_usable_hours?: number | null;
  consumed_fraction?: number | null;
  is_perishable?: boolean;
  basis?: string;
}

export interface UrgencyAssessment {
  class?: string;
  score?: number;
  remaining_usable_hours?: number | null;
  match_time_hours?: number | null;
  transit_hours?: number | null;
  transit_basis?: string;
  distance_km?: number | null;
  formula?: string;
  escalation_reasons?: string[];
}

/** `GET /food-loss/risks` row: nested `perishability` and `urgency` objects. */
export interface FoodLossRisk {
  listing_id: string;
  reference?: string;
  crop_id?: string;
  crop_name?: string;
  status?: string;
  quantity?: number;
  quantity_kg?: number;
  available_kg?: number;
  unit?: string;
  unit_price?: number | null;
  price_per_kg?: number | null;
  value_at_risk?: number | null;
  value_at_risk_ngn?: number | null;
  urgency?: string | UrgencyAssessment;
  urgency_class?: string;
  risk_score?: number;
  perishability?: PerishabilityProfile | number | null;
  perishability_hours?: number;
  remaining_usable_hours?: number | null;
  hours_remaining?: number | null;
  expires_at?: string | null;
  state?: string | null;
  lga?: string | null;
  farmer_id?: string;
  is_demo?: boolean;
  generated_at?: string;
  alternative_markets?: unknown[];
  urgent_buyers?: unknown[];
  storage_recommendations?: Recommendation[];
  buyer_recommendations?: Recommendation[];
  recommendations?: Recommendation[];
  reasons?: string[];
  listing?: Listing | null;
}

/** `GET /analytics/dashboard/cooperative_manager` payload. */
export interface CooperativeDashboard {
  role?: string;
  user_id?: string;
  requested_role?: string;
  scope?: string;
  cooperative?: Record<string, unknown> | null;
  farmers?: number;
  listings?: { total?: number; active?: number; volume_kg?: number } | null;
  completed_orders?: number;
  completed_value_ngn?: number;
  completed_volume_kg?: number;
  generated_at?: string;
  [key: string]: unknown;
}

/** `GET /farmers/me/analytics` payload. */
export interface FarmerAnalytics {
  farmer_id: string;
  listings_total?: number;
  listings_active?: number;
  volume_listed_kg?: number;
  volume_available_kg?: number;
  completed_orders?: number;
  revenue_ngn?: number;
  orders_total?: number;
  average_match_score?: number | null;
  matches_total?: number;
  farms_total?: number;
  verified?: boolean;
  reliability_score?: number;
  period?: string;
}

/** `GET /buyers/me/analytics` payload. */
export interface BuyerAnalytics {
  buyer_id: string;
  open_demands?: number;
  demands_total?: number;
  demand_quantity_kg?: number;
  fulfilled_quantity_kg?: number;
  orders_total?: number;
  orders_completed?: number;
  spend_ngn?: number;
  spend_completed_ngn?: number;
  quotes_total?: number;
  verified?: boolean;
  sources?: Record<string, string>;
  is_estimate?: boolean;
  extra?: Record<string, unknown>;
}

/** `GET /orders/stats/summary` payload (role-scoped). */
export interface OrderStats {
  scope?: string;
  total_orders: number;
  gross_value: number;
  paid_value: number;
  average_order_value?: number;
  completed_orders?: number;
  completed_volume_kg?: number;
  open_disputes?: number;
  by_status?: { status: string; count: number; value?: number }[];
  currency?: string;
  generated_at?: string;
}

export interface Recommendation {
  type?: string;
  title?: string;
  label?: string;
  name?: string;
  detail?: string;
  description?: string;
  id?: string;
  provider_id?: string;
  confidence?: number;
}

export interface FoodLossDashboard {
  generated_at?: string;
  listings_assessed?: number;
  by_urgency?: Record<string, number>;
  kg_at_risk?: number;
  value_at_risk_ngn?: number;
  rescued_kg_verified?: number;
  alerts_sent_today?: number;
  storage_capacity_available_kg?: number;
  top_risks?: FoodLossRisk[];
  currency?: string;
  notes?: string[];
  at_risk_kg?: number;
  rescued_kg?: number;
  at_risk_value?: number;
  rescued_value?: number;
  verified_rescued_kg?: number;
  estimated_rescued_kg?: number;
  risks?: FoodLossRisk[];
  urgency_breakdown?: Record<string, number>;
  totals?: Record<string, number>;
  as_of?: string;
}

/** `GET /risk/dashboard` payload. */
export interface RiskDashboard {
  generated_at?: string;
  open_alerts?: number;
  by_level?: Record<string, number>;
  by_risk_type?: Record<string, number>;
  critical_open?: number;
  high_open?: number;
  reviewed_today?: number;
  dismissed?: number;
  escalated?: number;
  top_entities?: Record<string, unknown>[];
  recent_alerts?: RiskAlert[];
  notes?: string[];
}

export interface QualityAssessment {
  id: string;
  listing_id: string;
  image_url?: string | null;
  grade_suggestion?: string | null;
  confidence: number;
  visible_indicators?: Record<string, unknown>;
  damage_detected: boolean;
  damage_notes?: string | null;
  shelf_life_estimate_days?: number | null;
  method: string;
  assessed_by: string;
  is_demo?: boolean;
  created_at?: string;
}

export interface QualityGuide {
  grades?: { grade: string; label?: string; description?: string; criteria?: string[] }[];
  notes?: string[];
  [key: string]: unknown;
}

export interface RiskAlert {
  id: string;
  entity_type: string;
  entity_id: string;
  risk_type: string;
  score: number;
  level: string;
  signals?: Record<string, unknown>;
  recommendation?: string | null;
  status: string;
  reviewed_by?: string | null;
  reviewed_at?: string | null;
  review_note?: string | null;
  created_at?: string;
  is_demo?: boolean;
}

export interface AiTask {
  id?: string;
  task_id: string;
  user_id?: string | null;
  conversation_id?: string | null;
  intent: string;
  channel?: string;
  status: string;
  request?: { message?: string; intent?: string; context?: Record<string, unknown> };
  plan?: { steps?: AiPlanStep[]; summary?: string; [key: string]: unknown };
  result?: Record<string, unknown>;
  error?: string | null;
  approval_required?: boolean;
  approval_id?: string | null;
  tokens_in?: number;
  tokens_out?: number;
  cost_usd?: number;
  duration_ms?: number | null;
  started_at?: string | null;
  finished_at?: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface AiPlanStep {
  step?: number;
  index?: number;
  agent?: string;
  agent_name?: string;
  title?: string;
  description?: string;
  status?: string;
  depends_on?: number[];
}

export interface AgentExecution {
  id: string;
  task_pk?: string;
  task_id: string;
  agent_name: string;
  step_index: number;
  status: string;
  input?: Record<string, unknown>;
  output?: Record<string, unknown>;
  tool_calls?: ToolCall[];
  duration_ms?: number | null;
  retries?: number;
  error?: string | null;
  tokens_in?: number;
  tokens_out?: number;
  cost_usd?: number;
  started_at?: string;
  finished_at?: string | null;
}

export interface ToolCall {
  tool?: string;
  tool_name?: string;
  name?: string;
  arguments?: Record<string, unknown>;
  result?: Record<string, unknown>;
  status?: string;
  duration_ms?: number | null;
  error?: string | null;
  at?: string;
}

export interface Approval {
  id: string;
  task_pk?: string;
  task_id: string;
  kind: string;
  title: string;
  summary?: string | null;
  proposed_action?: Record<string, unknown>;
  alternatives?: Record<string, unknown>[];
  status: string;
  required_roles?: string[];
  requested_by?: string;
  decided_by?: string | null;
  decided_at?: string | null;
  decision_note?: string | null;
  modifications?: Record<string, unknown>;
  expires_at?: string | null;
  created_at?: string;
}

export interface AiTrace {
  task?: AiTask;
  trace?: Record<string, unknown>[];
  executions?: AgentExecution[];
  events?: Record<string, unknown>[];
  [key: string]: unknown;
}

export interface CommandCentreAgent {
  name?: string;
  agent_name?: string;
  status: string;
  responsibilities?: string[];
  last_run_status?: string | null;
  last_run_at?: string | null;
  runs?: number;
  avg_duration_ms?: number | null;
  failures?: number;
  tokens?: number;
  cost_usd?: number;
  current_task_id?: string | null;
}

export interface CommandCentre {
  running_tasks?: AiTask[];
  recent_tasks?: AiTask[];
  agents?: CommandCentreAgent[];
  recent_tool_calls?: ToolCall[];
  failures?: { task_id?: string; agent_name?: string; error?: string; at?: string }[];
  pending_approvals?: Approval[];
  totals?: {
    tokens?: number;
    cost_usd?: number;
    tasks?: number;
    failures?: number;
    running?: number;
    pending_approvals?: number;
    [key: string]: number | undefined;
  };
  as_of?: string;
  generated_at?: string;
}

export interface AiHealth {
  provider?: string;
  mode?: string;
  llm?: string;
  orchestrator?: string;
  agents?: number;
  healthy?: boolean;
  runtime_mode?: Record<string, string>;
  [key: string]: unknown;
}

export interface Notification {
  id: string;
  channel?: string;
  category?: string;
  template?: string | null;
  title: string;
  body: string;
  payload?: Record<string, unknown>;
  status?: string;
  sent_at?: string | null;
  read_at?: string | null;
  created_at?: string;
}

export interface NotificationPreferences {
  channels?: Record<string, boolean>;
  categories?: Record<string, boolean>;
  language?: string;
  low_data_mode?: boolean;
  [key: string]: unknown;
}

export interface ImpactMetric {
  key?: string;
  metric?: string;
  kind?: string;
  label?: string;
  value: number;
  unit?: string | null;
  calculation?: string | null;
  computation?: string | null;
  source?: string | null;
  period?: string | null;
  period_start?: string | null;
  period_end?: string | null;
  is_estimate?: boolean;
  verified?: boolean;
  state?: string | null;
}

export interface ImpactSummary {
  metrics?: ImpactMetric[];
  records?: ImpactMetric[];
  period?: string;
  as_of?: string;
  is_demo?: boolean;
  [key: string]: unknown;
}

export interface RoleDashboard {
  role?: string;
  stats?: Record<string, number | string | null>;
  metrics?: ImpactMetric[];
  recent?: Record<string, unknown>[];
  [key: string]: unknown;
}

export interface AnalyticsDefinitions {
  metrics?: ImpactMetric[];
  definitions?: { key: string; label?: string; calculation?: string; unit?: string; source?: string }[];
  [key: string]: unknown;
}

export interface AuditLog {
  id: string;
  actor_id?: string | null;
  actor_role?: string | null;
  action: string;
  entity_type: string;
  entity_id?: string | null;
  before?: Record<string, unknown> | null;
  after?: Record<string, unknown> | null;
  ip_address?: string | null;
  request_id?: string | null;
  created_at?: string;
}

export interface AdminUser extends User {
  business_name?: string | null;
}

export interface VerificationQueue {
  farmers?: VerificationItem[];
  buyers?: VerificationItem[];
  transporters?: VerificationItem[];
  items?: VerificationItem[];
}

export interface VerificationItem {
  id: string;
  entity?: string;
  entity_type?: string;
  user_id?: string;
  full_name?: string;
  business_name?: string;
  company_name?: string;
  state?: string | null;
  lga?: string | null;
  verification_status?: string;
  created_at?: string;
  submitted_at?: string;
  documents?: string[];
}

export interface Dispute {
  id: string;
  order_id: string;
  raised_by?: string | null;
  against_id?: string | null;
  reason: string;
  description?: string | null;
  status: string;
  resolution?: string | null;
  resolved_at?: string | null;
  evidence?: Record<string, unknown>[];
  created_at?: string;
  order_number?: string | null;
  raised_by_name?: string | null;
}

export interface SupportTicket {
  id: string;
  user_id?: string | null;
  subject: string;
  body: string;
  category: string;
  priority: string;
  status: string;
  assigned_to?: string | null;
  resolution?: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface PlatformConfig {
  key: string;
  value: unknown;
  description?: string | null;
  updated_at?: string;
}

export interface AdminHealth {
  status?: string;
  database?: string;
  version?: string;
  uptime_seconds?: number;
  runtime_mode?: Record<string, string>;
  providers?: Record<string, string>;
  provider_modes?: Record<string, string>;
  agent_failures?: number;
  job_failures?: number;
  recent_agent_errors?: Record<string, unknown>[];
  checked_at?: string;
  jobs?: { task_name?: string; status?: string; last_run_at?: string; error?: string | null }[];
  counts?: Record<string, number>;
  [key: string]: unknown;
}

export interface Transaction {
  id: string;
  order_id?: string;
  order_number?: string | null;
  reference?: string;
  amount: number;
  currency?: string;
  status: string;
  provider?: string;
  channel?: string | null;
  paid_at?: string | null;
  created_at?: string;
  buyer_name?: string | null;
}

export interface AuthSession {
  id: string;
  user_agent?: string | null;
  ip_address?: string | null;
  created_at?: string;
  expires_at?: string;
  current?: boolean;
}

export interface StorageProvider {
  id: string;
  name: string;
  state: string;
  lga?: string | null;
  capacity_kg: number;
  available_capacity_kg: number;
  temperature_controlled: boolean;
  temperature_range?: string | null;
  price_per_kg_day?: number | null;
  verified: boolean;
  distance_km?: number | null;
}

export interface ResolvedVehicle extends Vehicle {
  distance_km?: number | null;
  availability?: VehicleAvailability | null;
}

export interface BuyerProfile {
  id: string;
  user_id: string;
  business_name: string;
  business_type: string;
  state: string;
  lga?: string | null;
  delivery_address?: string | null;
  verification_status: string;
  reliability_score?: number;
  credit_terms?: string | null;
  full_name?: string;
}
