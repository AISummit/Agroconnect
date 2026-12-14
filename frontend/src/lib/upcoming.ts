/**
 * Features that are already implemented in the API but intentionally presented as
 * "coming soon" in the product surface. The endpoints stay live so integrators,
 * the mobile app and the demo script can use them today.
 */
export type UpcomingStatus = "preview" | "planned";

export interface UpcomingFeature {
  key: string;
  title: string;
  tagline: string;
  description: string;
  status: UpcomingStatus;
  endpoints: string[];
  icon: string;
}

export const UPCOMING_FEATURES: UpcomingFeature[] = [
  {
    key: "quality-intelligence",
    title: "Quality intelligence",
    tagline: "Vision-assisted grading and inspection triage",
    description:
      "Upload produce photos and get a labelled first-pass quality read: visible damage, colour balance and shelf-life cues, plus an explicit inspection recommendation. Estimates are labelled as visual only until a certified inspector signs off.",
    status: "preview",
    icon: "eye",
    endpoints: [
      "POST /api/v1/quality/assess",
      "GET /api/v1/quality/assessments",
      "GET /api/v1/quality/guide",
    ],
  },
  {
    key: "risk-centre",
    title: "Risk & fraud signals",
    tagline: "Explainable flags for human review, never accusations",
    description:
      "Deterministic rules surface duplicate listings, unusual quantities, repeated cancellations, price outliers and payment failures. Each alert carries the rule id, the evidence and a recommendation to verify or review.",
    status: "preview",
    icon: "shield",
    endpoints: [
      "GET /api/v1/risk/alerts",
      "POST /api/v1/risk/scan",
      "POST /api/v1/risk/alerts/{id}/review",
      "GET /api/v1/risk/dashboard",
    ],
  },
  {
    key: "forecast-studio",
    title: "Forecast studio",
    tagline: "Supply, demand and price projections with honest confidence",
    description:
      "Seasonal models trained on the platform's own listings, demand requests and verified price observations. When there are not enough rows the API says so and falls back to a documented rule-based baseline.",
    status: "preview",
    icon: "trending-up",
    endpoints: [
      "POST /api/v1/forecast/run",
      "GET /api/v1/forecast",
      "GET /api/v1/forecast/models",
      "POST /api/v1/forecast/train",
    ],
  },
  {
    key: "whatsapp-voice",
    title: "WhatsApp & voice channel",
    tagline: "List produce by talking, in English or Yorùbá",
    description:
      "The webhook, message deduplication, conversation state and voice-note extraction are implemented server-side. The guided phone experience ships next, including confirmation before anything is committed.",
    status: "preview",
    icon: "bot",
    endpoints: [
      "POST /api/v1/whatsapp/webhook",
      "POST /api/v1/whatsapp/simulate",
      "POST /api/v1/whatsapp/voice",
      "GET /api/v1/conversations",
    ],
  },
  {
    key: "cold-storage",
    title: "Cold-storage marketplace",
    tagline: "Reserve verified capacity by the kilogram-day",
    description:
      "Storage providers publish real capacity and temperature ranges; reservations use an atomic check so capacity can never be oversold. Provider onboarding and the buyer-facing booking flow are next.",
    status: "planned",
    icon: "package",
    endpoints: [
      "GET /api/v1/storage/providers",
      "POST /api/v1/storage/providers",
      "POST /api/v1/storage/providers/{id}/reserve",
    ],
  },
];

export function findUpcoming(key: string | null): UpcomingFeature | undefined {
  return UPCOMING_FEATURES.find((feature) => feature.key === key);
}
