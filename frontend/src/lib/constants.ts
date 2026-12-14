import type { Role } from "./api/types";

export const DEMO_PASSWORD = "Demo1234!";

export interface DemoAccount {
  key: string;
  label: string;
  email: string;
  role: Role;
  description: string;
}

/** Seeded demo accounts from docs/BUILD_CONTRACT.md. Labelled "Demo accounts" in the UI. */
export const DEMO_ACCOUNTS: DemoAccount[] = [
  {
    key: "admin",
    label: "Admin",
    email: "admin@agroconnect.ng",
    role: "admin",
    description: "Verification queues, moderation, agent health",
  },
  {
    key: "farmer",
    label: "Farmer",
    email: "amina.farmer@agroconnect.ng",
    role: "farmer",
    description: "Listings, sales and harvest urgency",
  },
  {
    key: "buyer",
    label: "Buyer",
    email: "buyer.a@agroconnect.ng",
    role: "wholesaler",
    description: "Demand, matches and orders",
  },
  {
    key: "transporter",
    label: "Transporter",
    email: "musa.transport@agroconnect.ng",
    role: "transporter",
    description: "Vehicles, availability and deliveries",
  },
];

export const EXTRA_DEMO_ACCOUNTS: DemoAccount[] = [
  {
    key: "cooperative",
    label: "Cooperative manager",
    email: "manager@ilorin-coop.ng",
    role: "cooperative_manager",
    description: "Aggregated member supply and demand",
  },
  {
    key: "support",
    label: "Support officer",
    email: "support@agroconnect.ng",
    role: "support_officer",
    description: "Moderation and dispute resolution",
  },
];

export const ROLE_LABELS: Record<string, string> = {
  farmer: "Farmer",
  cooperative_manager: "Cooperative manager",
  buyer: "Buyer",
  wholesaler: "Wholesaler",
  retailer: "Retailer",
  restaurant: "Restaurant",
  transporter: "Transporter",
  storage_provider: "Storage provider",
  admin: "Administrator",
  support_officer: "Support officer",
};

export const SELLER_ROLES: Role[] = ["farmer", "cooperative_manager"];
export const BUYER_ROLES: Role[] = ["buyer", "wholesaler", "retailer", "restaurant", "cooperative_manager"];
export const STAFF_ROLES: Role[] = ["admin", "support_officer"];

/**
 * Canonical landing dashboard per role. Dashboards live at /farmer, /buyer,
 * /transporter, /cooperative and /admin; /dashboard/<role> only redirects here.
 */
export function dashboardPathForRole(role: string | null | undefined): string {
  switch (role) {
    case "farmer":
    case "cooperative_manager":
      return "/farmer";
    case "transporter":
    case "storage_provider":
      return "/transporter";
    case "admin":
    case "support_officer":
      return "/admin";
    case "buyer":
    case "wholesaler":
    case "retailer":
    case "restaurant":
      return "/buyer";
    default:
      return "/marketplace";
  }
}

/** Mirrors backend/app/constants.py ROLE_PERMISSIONS; the API remains authoritative. */
export const ROLE_PERMISSIONS: Record<string, string[]> = {
  farmer: [
    "listing:read", "demand:read", "match:read", "order:read", "market:read", "forecast:read",
    "notification:read", "ai:run", "ai:read", "ai:approve", "listing:create", "listing:update",
    "listing:delete", "quote:create", "quote:respond", "order:create", "order:update",
    "order:cancel", "payment:initiate",
  ],
  cooperative_manager: [
    "listing:read", "demand:read", "match:read", "order:read", "market:read", "forecast:read",
    "notification:read", "ai:run", "ai:read", "ai:approve", "listing:create", "listing:update",
    "listing:moderate", "demand:create", "demand:update", "demand:read_all", "quote:create",
    "quote:respond", "order:create", "order:read_all", "order:update", "payment:initiate",
    "match:run", "analytics:read", "logistics:read",
  ],
  buyer: [
    "listing:read", "demand:read", "match:read", "order:read", "market:read", "forecast:read",
    "notification:read", "ai:run", "ai:read", "ai:approve", "demand:create", "demand:update",
    "quote:create", "quote:respond", "order:create", "order:update", "order:cancel",
    "payment:initiate", "match:run",
  ],
  wholesaler: [
    "listing:read", "demand:read", "match:read", "order:read", "market:read", "forecast:read",
    "notification:read", "ai:run", "ai:read", "ai:approve", "demand:create", "demand:update",
    "demand:read_all", "quote:create", "quote:respond", "order:create", "order:update",
    "order:cancel", "payment:initiate", "match:run",
  ],
  retailer: [
    "listing:read", "demand:read", "match:read", "order:read", "market:read",
    "notification:read", "ai:run", "ai:read", "ai:approve", "demand:create", "demand:update",
    "quote:create", "quote:respond", "order:create", "order:update", "payment:initiate",
  ],
  restaurant: [
    "listing:read", "demand:read", "match:read", "order:read", "market:read",
    "notification:read", "ai:run", "ai:read", "ai:approve", "demand:create", "demand:update",
    "quote:create", "quote:respond", "order:create", "order:update", "payment:initiate",
  ],
  transporter: [
    "logistics:manage", "logistics:read", "delivery:update", "order:read",
    "notification:read", "market:read",
  ],
  storage_provider: ["storage:manage", "order:read", "notification:read", "market:read"],
  admin: ["*"],
  support_officer: [
    "listing:read", "listing:moderate", "demand:read", "demand:read_all", "match:read",
    "order:read", "order:read_all", "payment:verify", "logistics:read", "market:read",
    "forecast:read", "risk:read", "risk:review", "admin:disputes", "admin:moderate",
    "analytics:read", "notification:read", "ai:read", "ai:observe", "admin:audit", "ai:approve",
  ],
};

export const NIGERIAN_STATES = [
  "Abia", "Adamawa", "Akwa Ibom", "Anambra", "Bauchi", "Bayelsa", "Benue", "Borno",
  "Cross River", "Delta", "Ebonyi", "Edo", "Ekiti", "Enugu", "FCT", "Gombe", "Imo",
  "Jigawa", "Kaduna", "Kano", "Katsina", "Kebbi", "Kogi", "Kwara", "Lagos", "Nasarawa",
  "Niger", "Ogun", "Ondo", "Osun", "Oyo", "Plateau", "Rivers", "Sokoto", "Taraba",
  "Yobe", "Zamfara",
];

export const UNITS = [
  { code: "kg", label: "Kilogram", kilograms: 1 },
  { code: "g", label: "Gram", kilograms: 0.001 },
  { code: "tonne", label: "Tonne", kilograms: 1000 },
  { code: "bag_50", label: "50 kg bag", kilograms: 50 },
  { code: "bag_100", label: "100 kg bag", kilograms: 100 },
  { code: "basket", label: "Basket", kilograms: 25 },
  { code: "crate", label: "Crate", kilograms: 20 },
  { code: "tuber", label: "Tuber", kilograms: 2.5 },
  { code: "bunch", label: "Bunch", kilograms: 5 },
  { code: "piece", label: "Piece", kilograms: 1 },
  { code: "litre", label: "Litre", kilograms: 1 },
];

export const GRADES = [
  { value: "A", label: "Grade A — Premium" },
  { value: "B", label: "Grade B — Good" },
  { value: "C", label: "Grade C — Fair" },
  { value: "D", label: "Grade D — Processing only" },
];

export const LANGUAGES = [
  { value: "en", label: "English" },
  { value: "yo", label: "Yorùbá" },
  { value: "ha", label: "Hausa" },
  { value: "ig", label: "Igbo" },
];

export const LISTING_STATUS_TONES: Record<string, "neutral" | "success" | "warning" | "danger" | "info"> = {
  draft: "neutral",
  pending_review: "warning",
  active: "success",
  partially_reserved: "info",
  reserved: "info",
  sold: "neutral",
  expired: "danger",
  rejected: "danger",
};

export const ORDER_STATUS_TONES: Record<string, "neutral" | "success" | "warning" | "danger" | "info"> = {
  draft: "neutral",
  awaiting_approval: "warning",
  quoted: "info",
  accepted: "info",
  reserved: "info",
  awaiting_payment: "warning",
  paid: "success",
  awaiting_pickup: "info",
  in_transit: "info",
  delivered: "success",
  completed: "success",
  disputed: "danger",
  cancelled: "danger",
  refunded: "neutral",
};

export const ORDER_TRANSITIONS: Record<string, string[]> = {
  draft: ["awaiting_approval", "quoted", "cancelled"],
  awaiting_approval: ["quoted", "accepted", "cancelled"],
  quoted: ["accepted", "cancelled"],
  accepted: ["reserved", "awaiting_payment", "cancelled"],
  reserved: ["awaiting_payment", "cancelled"],
  awaiting_payment: ["paid", "cancelled"],
  paid: ["awaiting_pickup", "refunded", "disputed"],
  awaiting_pickup: ["in_transit", "cancelled", "refunded"],
  in_transit: ["delivered", "disputed"],
  delivered: ["completed", "disputed"],
  completed: ["disputed", "refunded"],
  disputed: ["completed", "refunded", "cancelled"],
  cancelled: [],
  refunded: [],
};

export const DELIVERY_TRANSITIONS: Record<string, string[]> = {
  assigned: ["en_route", "cancelled"],
  en_route: ["picked_up", "failed"],
  picked_up: ["in_transit", "failed"],
  in_transit: ["delivered", "failed"],
  delivered: [],
  failed: ["assigned", "cancelled"],
  disputed: [],
  cancelled: [],
};

export const STATUS_TONES: Record<string, "neutral" | "success" | "warning" | "danger" | "info"> = {
  ...LISTING_STATUS_TONES,
  ...ORDER_STATUS_TONES,
  open: "info",
  pending: "warning",
  verified: "success",
  rejected: "danger",
  matched: "info",
  fulfilled: "success",
  sent: "info",
  countered: "warning",
  accepted: "success",
  expired: "neutral",
  initiated: "warning",
  paid: "success",
  failed: "danger",
  refunded: "neutral",
  running: "info",
  completed: "success",
  awaiting_approval: "warning",
  approved: "success",
  modified: "warning",
  escalated: "danger",
  paused: "warning",
  cancelled: "danger",
  assigned: "info",
  en_route: "info",
  picked_up: "info",
  in_transit: "info",
  delivered: "success",
  under_review: "warning",
  resolved: "success",
  dismissed: "neutral",
  reviewed: "neutral",
  active: "success",
  draft: "neutral",
  available: "success",
  suspended: "danger",
};

export const NAV_SECTIONS: {
  title: string;
  items: { href: string; label: string; roles?: Role[]; icon: string; badge?: "soon" }[];
}[] = [
  {
    title: "Overview",
    items: [
      { href: "/farmer", label: "Farmer dashboard", roles: ["farmer", "cooperative_manager"], icon: "sprout" },
      { href: "/buyer", label: "Buyer dashboard", roles: ["buyer", "wholesaler", "retailer", "restaurant", "cooperative_manager"], icon: "shopping-basket" },
      { href: "/transporter", label: "Transporter dashboard", roles: ["transporter", "storage_provider"], icon: "truck" },
      { href: "/cooperative", label: "Cooperative", roles: ["cooperative_manager", "admin", "support_officer"], icon: "users" },
      { href: "/admin", label: "Admin dashboard", roles: ["admin", "support_officer"], icon: "shield" },
    ],
  },
  {
    title: "Trade",
    items: [
      { href: "/marketplace", label: "Marketplace", icon: "store" },
      { href: "/listings/new", label: "Create listing", roles: ["farmer", "cooperative_manager"], icon: "plus-circle" },
      { href: "/demand", label: "Demand board", icon: "clipboard-list" },
      { href: "/demand/new", label: "New demand", roles: ["buyer", "wholesaler", "retailer", "restaurant", "cooperative_manager"], icon: "file-plus" },
      { href: "/quotes", label: "Quotes", icon: "receipt" },
      { href: "/orders", label: "Orders", icon: "package" },
      { href: "/logistics", label: "Logistics", icon: "truck" },
    ],
  },
  {
    title: "Intelligence",
    items: [
      { href: "/market-intelligence", label: "Market intelligence", icon: "trending-up" },
      { href: "/food-loss", label: "Food loss", icon: "leaf" },
      { href: "/impact", label: "Impact", icon: "bar-chart" },
    ],
  },
  {
    title: "AI",
    items: [
      { href: "/ai/assistant", label: "AI assistant", icon: "bot" },
      { href: "/ai/command-centre", label: "Command centre", icon: "activity" },
    ],
  },
  {
    title: "Administration",
    items: [
      { href: "/admin/users", label: "Users", roles: ["admin", "support_officer"], icon: "users" },
      { href: "/admin/verifications", label: "Verifications", roles: ["admin", "support_officer"], icon: "badge-check" },
      { href: "/admin/moderation", label: "Moderation", roles: ["admin", "support_officer"], icon: "eye" },
      { href: "/admin/transactions", label: "Transactions", roles: ["admin", "support_officer"], icon: "credit-card" },
      { href: "/admin/disputes", label: "Disputes", roles: ["admin", "support_officer"], icon: "scale" },
      { href: "/admin/config", label: "Configuration", roles: ["admin"], icon: "settings" },
      { href: "/admin/audit-log", label: "Audit log", roles: ["admin", "support_officer"], icon: "scroll" },
      { href: "/admin/support-tickets", label: "Support tickets", roles: ["admin", "support_officer"], icon: "life-buoy" },
      { href: "/admin/system-health", label: "System health", roles: ["admin", "support_officer"], icon: "heart-pulse" },
    ],
  },
  {
    title: "Coming soon",
    items: [
      { href: "/coming-soon#quality-intelligence", label: "Quality intelligence", icon: "eye", badge: "soon" },
      { href: "/coming-soon#risk-centre", label: "Risk & fraud signals", icon: "shield", badge: "soon" },
      { href: "/coming-soon#forecast-studio", label: "Forecast studio", icon: "trending-up", badge: "soon" },
      { href: "/coming-soon#whatsapp-voice", label: "WhatsApp & voice", icon: "bot", badge: "soon" },
      { href: "/coming-soon#cold-storage", label: "Cold storage", icon: "package", badge: "soon" },
    ],
  },
  {
    title: "Account",
    items: [
      { href: "/notifications", label: "Notifications", icon: "bell" },
      { href: "/settings", label: "Settings", icon: "settings" },
    ],
  },
];

export const DEMO_MODE = process.env.NEXT_PUBLIC_DEMO_MODE === "1";
