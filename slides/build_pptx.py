"""Build the two AGROCONNECT AI PowerPoint decks from one shared style.

    .venv/bin/python slides/build_pptx.py

Outputs:
    slides/AGROCONNECT-AI-full-deck.pptx   (20 slides, full product story)
    slides/AGROCONNECT-AI-8-slides.pptx    (8 slides, first three are field research)
"""
from __future__ import annotations

from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Inches, Pt

OUT = Path(__file__).resolve().parent

BG = RGBColor(0x08, 0x26, 0x16)
CARD = RGBColor(0x0E, 0x33, 0x20)
LINE = RGBColor(0x1D, 0x4A, 0x32)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
BODY = RGBColor(0xE4, 0xEF, 0xE7)
MUTED = RGBColor(0xA9, 0xC3, 0xB4)
FAINT = RGBColor(0x8A, 0xA8, 0x97)
ACCENT = RGBColor(0x4A, 0xDE, 0x80)

SERIF = "Georgia"
SANS = "Calibri"

W, H = Inches(13.333), Inches(7.5)
MARGIN = Inches(0.85)


def blank(prs: Presentation):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    bg = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, W, H)
    bg.fill.solid()
    bg.fill.fore_color.rgb = BG
    bg.line.fill.background()
    bg.shadow.inherit = False
    return slide


def text(slide, left, top, width, height, value, *, size=16, bold=False, color=BODY,
         font=SANS, align=PP_ALIGN.LEFT, spacing=1.15, anchor=MSO_ANCHOR.TOP):
    box = slide.shapes.add_textbox(left, top, width, height)
    frame = box.text_frame
    frame.word_wrap = True
    frame.vertical_anchor = anchor
    frame.margin_left = frame.margin_right = 0
    frame.margin_top = frame.margin_bottom = 0
    lines = value.split("\n")
    for index, line in enumerate(lines):
        para = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        para.alignment = align
        para.line_spacing = spacing
        run = para.add_run()
        run.text = line
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.name = font
        run.font.color.rgb = color
    return box


def eyebrow(slide, value, top=Inches(0.72)):
    text(slide, MARGIN, top, Inches(11.5), Inches(0.3), value.upper(), size=11.5, bold=True, color=ACCENT)


def title(slide, value, top=Inches(1.02), size=33):
    text(slide, MARGIN, top, Inches(11.6), Inches(1.45), value, size=size, bold=True, color=WHITE, font=SERIF, spacing=1.02)


def bullets(slide, items, top, *, size=15, left=MARGIN, width=Inches(11.5), height=Inches(3.6), color=BODY):
    box = slide.shapes.add_textbox(left, top, width, height)
    frame = box.text_frame
    frame.word_wrap = True
    frame.margin_left = frame.margin_right = 0
    for index, item in enumerate(items):
        para = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        para.line_spacing = 1.18
        para.space_after = Pt(9)
        run = para.add_run()
        run.text = f"\u2022  {item}"
        run.font.size = Pt(size)
        run.font.name = SANS
        run.font.color.rgb = color
    return box


def card(slide, left, top, width, height, heading, body=None, stat=None):
    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, width, height)
    shape.adjustments[0] = 0.06
    shape.fill.solid()
    shape.fill.fore_color.rgb = CARD
    shape.line.color.rgb = LINE
    shape.line.width = Pt(0.75)
    shape.shadow.inherit = False
    pad = Inches(0.22)
    if stat:
        text(slide, left + pad, top + pad, width - 2 * pad, Inches(0.75), stat, size=30, bold=True,
             color=WHITE, font=SERIF, spacing=0.95)
        text(slide, left + pad, top + pad + Inches(0.72), width - 2 * pad, height - Inches(1.0), body or "",
             size=10.5, color=MUTED, spacing=1.12)
    else:
        text(slide, left + pad, top + pad, width - 2 * pad, Inches(0.35), heading.upper(), size=10.5,
             bold=True, color=ACCENT)
        text(slide, left + pad, top + pad + Inches(0.36), width - 2 * pad, height - Inches(0.6), body or "",
             size=12.5, color=BODY, spacing=1.15)
    return shape


def footer(slide, note, number):
    line = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, MARGIN, Inches(6.72), Inches(11.63), Emu(9525))
    line.fill.solid()
    line.fill.fore_color.rgb = LINE
    line.line.fill.background()
    text(slide, MARGIN, Inches(6.85), Inches(8.6), Inches(0.3), note, size=9.5, color=FAINT)
    text(slide, Inches(10.4), Inches(6.85), Inches(2.07), Inches(0.3), number, size=9.5, color=FAINT,
         align=PP_ALIGN.RIGHT)


def credits_slide(prs, number, total, note):
    slide = blank(prs)
    eyebrow(slide, "With thanks")
    title(slide, "Credits")
    rows = [
        ("Neo by Project Discovery", "Agent platform used to design, build, test and operate AGROCONNECT AI", "Build partner"),
        ("DeepSeek", "Model and reasoning infrastructure behind the AI experience", "AI partner"),
        ("Kwara AI", "Organiser of the programme and host of the Kwara build", "Organiser"),
    ]
    top = Inches(2.5)
    for name, detail, tag in rows:
        shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, MARGIN, top, Inches(11.63), Inches(1.05))
        shape.adjustments[0] = 0.12
        shape.fill.solid()
        shape.fill.fore_color.rgb = CARD
        shape.line.color.rgb = LINE
        shape.line.width = Pt(0.75)
        shape.shadow.inherit = False
        text(slide, MARGIN + Inches(0.3), top + Inches(0.17), Inches(8.0), Inches(0.34), name, size=18, bold=True, color=WHITE)
        text(slide, MARGIN + Inches(0.3), top + Inches(0.55), Inches(8.0), Inches(0.34), detail, size=10.5, color=MUTED)
        text(slide, Inches(10.1), top + Inches(0.36), Inches(2.2), Inches(0.3), tag, size=10, bold=True, color=ACCENT, align=PP_ALIGN.RIGHT)
        top += Inches(1.2)
    text(slide, MARGIN, Inches(6.15), Inches(11.6), Inches(0.4), note, size=13, color=MUTED)
    footer(slide, "Credits", f"{number} / {total}")


def full_deck():
    prs = Presentation()
    prs.slide_width, prs.slide_height = W, H
    total = 20

    s = blank(prs)
    eyebrow(s, "AGROCONNECT AI  \u00b7  Kwara State, Nigeria", top=Inches(1.5))
    text(s, MARGIN, Inches(2.15), Inches(11.6), Inches(2.2), "From farm to market,\nwithout the waste.", size=48, bold=True, color=WHITE, font=SERIF, spacing=1.0)
    text(s, MARGIN, Inches(4.05), Inches(10.6), Inches(0.9),
         "An AI coordination layer for agricultural supply chains: supply, demand, verified prices, transport and proof of delivery in one shared record.",
         size=16, color=MUTED)
    stats = [("8", "AI agents in one orchestrated graph"), ("244", "live API routes, OpenAPI documented"),
             ("451", "backend tests passing"), ("20+", "role-aware screens + Expo app")]
    left = MARGIN
    for stat, caption in stats:
        card(s, left, Inches(5.15), Inches(2.74), Inches(1.28), "", caption, stat=stat)
        left += Inches(2.96)
    footer(s, "Reducing food waste. Connecting farmers. Feeding communities.", f"1 / {total}")

    s = blank(prs)
    eyebrow(s, "The problem")
    title(s, "Food is lost in the gap, not on the farm")
    stats = [("40%", "of every harvest lost each season by Kwara farmers \u2014 NSPRI, Ilorin"),
             ("\u20a63.5tn", "Nigeria's annual post-harvest loss, above the five-year agriculture budget \u2014 BusinessDay, Sep 2024"),
             ("~50%", "of fresh produce lost post-harvest \u2014 USAID (Apr 2024) and FAO (Sep 2024)")]
    left = MARGIN
    for stat, caption in stats:
        card(s, left, Inches(2.6), Inches(3.72), Inches(1.85), "", caption, stat=stat)
        left += Inches(3.95)
    bullets(s, [
        "Transport is the choke point: in Kwara, transport cost is the biggest drag on tomato margins; poor roads come next (IJAER study, Ilorin / Omu-Aran / Offa).",
        "Cold capacity barely exists: NSPRI estimates ~300 cold-chain hubs are needed; fewer than 10 exist today.",
        "Prices whipsaw: a big basket of tomatoes rose 71%, from \u20a635,000 to \u20a660,000, between January and April 2025 (BusinessDay).",
    ], Inches(4.7), size=14)
    footer(s, "Sources: NSPRI \u00b7 BusinessDay \u00b7 USAID \u00b7 FAO \u00b7 IJAER", f"2 / {total}")

    s = blank(prs)
    eyebrow(s, "Why current tools fail")
    title(s, "Four broken links in the chain")
    quad = [("1 \u00b7 Fragmented discovery", "Supply lives in WhatsApp groups and phone books. Buyers cannot see what exists today, in what grade, where."),
            ("2 \u00b7 No trustworthy price", "Quoted prices have no source, no timestamp and no confidence, so nobody can prove a fair offer."),
            ("3 \u00b7 Transport is blind", "Nobody knows which truck is free, what it can carry, or what the trip should cost before committing."),
            ("4 \u00b7 Waste is invisible", "Produce spoils quietly. No one tracks usable hours, matches urgent stock to nearby buyers, or counts what was rescued.")]
    for index, (heading, body) in enumerate(quad):
        col, row = index % 2, index // 2
        card(s, MARGIN + col * Inches(6.0), Inches(2.55) + row * Inches(1.72), Inches(5.72), Inches(1.55), heading, body)
    text(s, MARGIN, Inches(6.05), Inches(11.6), Inches(0.5),
         "The result: farmers sell late and cheap, buyers overpay, and edible food rots in transit. Another listing board does not fix coordination.",
         size=13.5, color=MUTED)
    footer(s, "Diagnosis from field research and platform discovery", f"3 / {total}")

    s = blank(prs)
    eyebrow(s, "The product")
    title(s, "Coordination infrastructure, not another marketplace")
    bullets(s, [
        "One record per trade: listing \u2192 match \u2192 quote \u2192 order \u2192 payment \u2192 delivery \u2192 verified impact.",
        "Agents that act, then ask: the AI proposes and a human approves every financial commitment.",
        "Provenance everywhere: every price carries source, timestamp, confidence and staleness.",
        "Honest fallbacks: when a provider is not configured the API says so instead of inventing a result.",
    ], Inches(2.5), width=Inches(7.3), size=15)
    card(s, Inches(8.55), Inches(2.45), Inches(3.9), Inches(3.55), "Five layers",
         "Marketplace and demand board\nExplainable matching engine\nMulti-agent orchestration with approvals\nLogistics, storage and delivery proof\nImpact ledger with calculations")
    text(s, MARGIN, Inches(6.1), Inches(11.6), Inches(0.4), "Runs today on SQLite; the Postgres + PostGIS migration is included.", size=12.5, color=MUTED)
    footer(s, "Product", f"4 / {total}")

    s = blank(prs)
    eyebrow(s, "Product tour")
    title(s, "Every role gets its own surface")
    roles = [("Farmer / cooperative", "Dashboard, listing wizard, harvest urgency, sales, impact."),
             ("Buyer", "Demand board, matches, quotes, orders, delivery tracking."),
             ("Transporter", "Vehicles, availability windows, deliveries, proof of delivery."),
             ("Storage provider", "Capacity, temperature range, reservations that cannot be oversold."),
             ("Admin / support", "Verification queues, moderation, transactions, disputes, audit, health."),
             ("AI surfaces", "Assistant, command centre with live executions, approvals and token spend.")]
    for index, (heading, body) in enumerate(roles):
        col, row = index % 3, index // 3
        card(s, MARGIN + col * Inches(3.95), Inches(2.55) + row * Inches(1.85), Inches(3.7), Inches(1.65), heading, body)
    text(s, MARGIN, Inches(6.2), Inches(11.6), Inches(0.4),
         "Plus landing page, marketplace, market intelligence, food-loss workspace, impact ledger, notifications and settings \u2014 responsive to 360px.",
         size=12, color=MUTED)
    footer(s, "Interfaces", f"5 / {total}")

    s = blank(prs)
    eyebrow(s, "Farmer journey")
    title(s, "List produce in the way that suits the farm")
    card(s, MARGIN, Inches(2.5), Inches(5.72), Inches(2.9), "Web wizard",
         "Crop, variety, grade, quantity with a Nigerian unit\nGPS or map pin, harvest and availability dates\nAsking price, photos, usable window")
    card(s, Inches(6.75), Inches(2.5), Inches(5.72), Inches(2.9), "Voice / WhatsApp / offline",
         "Speak or type: 200 crates of tomatoes, Ilorin West, 48 hours\nDeterministic extraction in English and Yoruba crop words\nMobile drafts and outbox sync on reconnect, with conflict banners")
    text(s, MARGIN, Inches(5.75), Inches(11.6), Inches(0.8),
         "Units are configurable per crop \u2014 a tomato crate is 20 kg, a tomato basket is 50 kg, the platform basket is 25 kg \u2014 and conversions come from the database, not hardcoded constants.",
         size=12.5, color=MUTED)
    footer(s, "Supply capture", f"6 / {total}")

    s = blank(prs)
    eyebrow(s, "Buyer journey")
    title(s, "Demand becomes a ranked, explained shortlist")
    bullets(s, [
        "Post a requirement: crop, quantity, grade, budget, delivery window, recurring cadence.",
        "See supply that actually exists, filtered by real availability, never a stale catalogue.",
        "Negotiate with quotations, counters and a full history chain.",
        "Create an order that reserves stock atomically, so two buyers cannot buy the same crates.",
    ], Inches(2.5), width=Inches(7.3), size=15)
    card(s, Inches(8.55), Inches(2.45), Inches(3.9), Inches(3.2), "Proof from the live demo",
         "LST-DEMO200: 200 crates of grade-A tomato at \u20a618,000 per crate.\n\nBuyer A (DMD-DEMOA100) and Buyer B (DMD-DEMOB100) both match at 100 crates, scoring 98.9 and 98.6 with a per-factor breakdown.")
    footer(s, "Demand and discovery", f"7 / {total}")

    s = blank(prs)
    eyebrow(s, "Matching engine")
    title(s, "Explainable, not opaque")
    bullets(s, [
        "Weighted score across crop fit, quantity, distance, price, grade, delivery timing and supplier reliability.",
        "Every persisted match stores its factor breakdown and a plain-language explanation a farmer can read.",
        "Re-running matching is idempotent: accepted and rejected decisions survive, with no duplicate rows.",
        "Only a party to the match can accept or reject it, and acceptance never silently creates an order.",
    ], Inches(2.5), size=14.5)
    stats = [("98.9", "Buyer A \u2014 Ilorin West, 100 crates"), ("98.6", "Buyer B \u2014 Ilorin East, 100 crates"),
             ("7", "weighted factors, all inspectable")]
    left = MARGIN
    for stat, caption in stats:
        card(s, left, Inches(5.05), Inches(3.72), Inches(1.3), "", caption, stat=stat)
        left += Inches(3.95)
    footer(s, "Matching", f"8 / {total}")

    s = blank(prs)
    eyebrow(s, "Market intelligence")
    title(s, "Prices you can audit")
    bullets(s, [
        "Every observation stores source, observed_at, confidence and is_demo, plus computed age_hours and stale.",
        "Trends are computed from real buckets (OLS slope and R\u00b2 on bucket medians), not invented points.",
        "Market comparison ranks markets for a crop and state and shows the best/worst spread.",
        "Recommendations cite the observations behind them and say 'insufficient verified data' rather than guessing.",
    ], Inches(2.5), size=15)
    text(s, MARGIN, Inches(5.9), Inches(11.6), Inches(0.6),
         "Seeded demo observations are labelled, and a thin or stale series is reported honestly instead of being smoothed into a confident number.",
         size=12.5, color=MUTED)
    footer(s, "Market data", f"9 / {total}")

    s = blank(prs)
    eyebrow(s, "Food-loss engine")
    title(s, "Act before the produce dies")
    trio = [("Perishability rules", "Configurable per crop and handling condition, sourced from the crop profile with an explicit fallback."),
            ("Urgency signal", "Remaining usable hours and a spoilage score with named factors: critical, urgent, watch, stable."),
            ("Action, not alerts", "Nearest cold storage with real capacity, nearby buyers, alternative markets, and one-tap actions.")]
    left = MARGIN
    for heading, body in trio:
        card(s, left, Inches(2.55), Inches(3.72), Inches(1.85), heading, body)
        left += Inches(3.95)
    text(s, MARGIN, Inches(4.75), Inches(11.6), Inches(1.2),
         "Verified rescue only: produce counts as rescued when the order is delivered or completed and an ImpactRecord is written \u2014 never merely because an alert was sent.\n\nLive demo: tomato stock scored 64/100 urgency, flagged as \u20a63.6m at risk with 48 hours usable.",
         size=13.5, color=BODY)
    footer(s, "Food loss", f"10 / {total}")

    s = blank(prs)
    eyebrow(s, "Multi-agent AI")
    title(s, "One orchestrator, eight specialists")
    agents = [("Supply", "Quantifies unreserved stock the farmer actually has."), ("Demand", "Finds open buyer requirements for the crop and region."),
              ("Market", "Retrieves verified observations with provenance."), ("Matching", "Ranks counterparties with a weighted score."),
              ("Logistics", "Estimates cost and capacity; never claims availability."), ("Quality", "Visual grading triage, labelled as an estimate."),
              ("Negotiation", "Fair offer ranges grounded in verified prices."), ("Risk", "Flags signals for review, never accuses.")]
    for index, (heading, body) in enumerate(agents):
        col, row = index % 4, index // 4
        card(s, MARGIN + col * Inches(2.96), Inches(2.5) + row * Inches(1.6), Inches(2.74), Inches(1.42), heading, body)
    text(s, MARGIN, Inches(5.85), Inches(11.6), Inches(0.7),
         "LangGraph state machine with typed state, persistent checkpoints, retries, per-node durations, tool-call records and token/cost tracking \u2014 every execution visible on a live command centre.",
         size=12.5, color=MUTED)
    footer(s, "Agent architecture", f"11 / {total}")

    s = blank(prs)
    eyebrow(s, "Human in the loop")
    title(s, "The AI proposes. A person commits.")
    bullets(s, [
        "A task stops at awaiting approval with a structured proposal: buyer, quantity, price, transport estimate and risk flags.",
        "Approve, reject, modify, escalate or pause, with the note and reason persisted.",
        "No order exists before approval, and approval is idempotent so a retried decision cannot double-create.",
        "Users can inject instructions mid-run, pause and resume, cancel uncommitted work, or report a wrong answer.",
    ], Inches(2.5), width=Inches(7.3), size=15)
    card(s, Inches(8.55), Inches(2.45), Inches(3.9), Inches(2.9), "Why it matters here",
         "A farmer in Ilorin sees exactly what will be sold, to whom, at what price, and what the truck will cost \u2014 before anything becomes a commitment.")
    footer(s, "Approvals", f"12 / {total}")

    s = blank(prs)
    eyebrow(s, "Logistics")
    title(s, "Costed, capacity-checked, consolidated")
    bullets(s, [
        "Transparent estimate: base fee + distance \u00d7 tonnes \u00d7 rate + refrigeration surcharge, itemised with rule provenance.",
        "Availability is only reported when a confirmed vehicle window covers the required date, origin state and load.",
        "Assignment creates a delivery with a tracking code; consolidation checks whether several orders fit one vehicle.",
        "Tracking events, proof-of-delivery photo and signature, buyer confirmation, and disputes when reality differs.",
    ], Inches(2.5), size=15)
    text(s, MARGIN, Inches(5.9), Inches(11.6), Inches(0.6),
         "Distance uses an internal haversine implementation against state centroids, so the platform works without a maps key; Google or OSM stays a configuration switch.",
         size=12.5, color=MUTED)
    footer(s, "Logistics", f"13 / {total}")

    s = blank(prs)
    eyebrow(s, "Money and messages")
    title(s, "Payments and notifications that cannot lie")
    card(s, MARGIN, Inches(2.5), Inches(5.72), Inches(2.95), "Payments",
         "Paystack and Flutterwave adapters behind one interface\nSignature-verified webhooks, idempotent by provider event id\nAn order is paid only from a verified server-side event\nRefunds are staff-only and labelled when the provider is sandbox")
    card(s, Inches(6.75), Inches(2.5), Inches(5.72), Inches(2.95), "Notifications",
         "In-app, SMS, email, WhatsApp and push behind one service\nPer-user channel and category preferences\nDelivery status and retries recorded per message\nConsole adapters report simulated rather than pretending to send")
    footer(s, "Transactions", f"14 / {total}")

    s = blank(prs)
    eyebrow(s, "Trust and administration")
    title(s, "A control room for the platform")
    trio = [("Verification", "Farmer, buyer and transporter queues with audited decisions."),
            ("Moderation", "Listing queue, rejection reasons and duplicate detection."),
            ("Disputes", "Opened by a party, reviewed and resolved with evidence attached.")]
    left = MARGIN
    for heading, body in trio:
        card(s, left, Inches(2.55), Inches(3.72), Inches(1.6), heading, body)
        left += Inches(3.95)
    text(s, MARGIN, Inches(4.55), Inches(11.6), Inches(1.4),
         "Every mutation writes an audit row with actor, role, before/after, IP and request id. Support can read transactions and moderate; only an admin changes roles or platform configuration.",
         size=13.5, color=BODY)
    footer(s, "Administration", f"15 / {total}")

    s = blank(prs)
    eyebrow(s, "Impact")
    title(s, "Numbers with a provenance trail")
    text(s, MARGIN, Inches(2.35), Inches(11.6), Inches(0.4),
         "Twelve metrics, each returning value, unit, calculation, source, period and whether it is measured or estimated.", size=13, color=MUTED)
    metrics = [("Registered farmers", "COUNT(users) WHERE role='farmer'"),
               ("Verified buyers", "COUNT(buyer_profiles) WHERE verified"),
               ("Volume coordinated", "SUM(order.quantity_kg) completed"),
               ("Verified rescued", "SUM(ImpactRecord) food_rescue_verified"),
               ("Matching time", "AVG(listing \u2192 matched_at) hours"),
               ("Delivery success", "delivered / assigned"),
               ("Logistics cost", "AVG(delivery.cost) completed"),
               ("Transaction value", "SUM(order.total_amount) paid/completed")]
    for index, (heading, body) in enumerate(metrics):
        col, row = index % 4, index // 4
        card(s, MARGIN + col * Inches(2.96), Inches(2.9) + row * Inches(1.5), Inches(2.74), Inches(1.32), heading, body)
    footer(s, "Impact ledger", f"16 / {total}")

    s = blank(prs)
    eyebrow(s, "Engineering")
    title(s, "Built to be reviewed, not just demoed")
    stats = [("244", "API routes across 27 domain routers"), ("47", "normalised tables with Alembic migrations"),
             ("451", "tests passing, including concurrency and webhook replays"), ("0", "silent mocks \u2014 every fallback is labelled")]
    left = MARGIN
    for stat, caption in stats:
        card(s, left, Inches(2.5), Inches(2.74), Inches(1.55), "", caption, stat=stat)
        left += Inches(2.96)
    bullets(s, [
        "FastAPI + SQLAlchemy 2 + Pydantic v2 with one error envelope, page envelopes, rate limiting and JWT refresh rotation with reuse detection.",
        "Next.js 15 App Router with React Query, zod-validated forms, role-aware navigation and real loading, empty and error states.",
        "Expo mobile app with offline drafts and an outbox queue; Docker Compose, CI pipeline and a one-command launcher included.",
    ], Inches(4.35), size=13.5)
    footer(s, "Stack and quality", f"17 / {total}")

    s = blank(prs)
    eyebrow(s, "Demo scenario")
    title(s, "200 crates, 48 hours, two buyers")
    bullets(s, [
        "Farmer Amina submits LST-DEMO200: 200 crates of grade-A tomato at \u20a618,000 per crate in Ilorin West.",
        "The orchestrator classifies intent, plans, then runs supply, demand, market, matching, logistics and risk.",
        "The task stops at awaiting approval with two ranked buyers, a costed transport estimate and risk flags.",
        "The farmer approves; two orders are created at 100 crates each and \u20a61,827,000 each, stock reserved exactly once.",
        "The command centre shows every execution, and the impact ledger updates from the stored rows.",
    ], Inches(2.5), size=14.5)
    text(s, MARGIN, Inches(6.0), Inches(11.6), Inches(0.4),
         "Runs with no paid integration: deterministic agent provider, sandbox payments, dry-run WhatsApp.", size=12.5, color=ACCENT)
    footer(s, "End-to-end", f"18 / {total}")

    s = blank(prs)
    eyebrow(s, "Roadmap")
    title(s, "Shipped now, previewed next")
    card(s, MARGIN, Inches(2.5), Inches(5.72), Inches(3.1), "Live today",
         "Marketplace, matching, quotes, orders and payments\nAI assistant and command centre with approvals\nMarket intelligence, food-loss workspace, impact ledger\nLogistics, deliveries, disputes, admin and analytics")
    card(s, Inches(6.75), Inches(2.5), Inches(5.72), Inches(3.1), "API live, screens coming",
         "Quality intelligence (vision triage)\nRisk and fraud signals\nForecast studio\nWhatsApp and voice channel\nCold-storage marketplace")
    text(s, MARGIN, Inches(5.85), Inches(11.6), Inches(0.5),
         "Preview endpoints are already callable; the interface ships next. Nothing is removed to make the demo look finished.", size=12.5, color=MUTED)
    footer(s, "Roadmap", f"19 / {total}")

    credits_slide(prs, 20, total, "Thank you \u2014 questions, and then let's run the demo.")

    path = OUT / "AGROCONNECT-AI-full-deck.pptx"
    prs.save(path)
    return path, len(prs.slides.__iter__.__self__._sldIdLst)


def short_deck():
    prs = Presentation()
    prs.slide_width, prs.slide_height = W, H
    total = 8

    s = blank(prs)
    eyebrow(s, "AGROCONNECT AI  \u00b7  Kwara State, Nigeria", top=Inches(1.4))
    text(s, MARGIN, Inches(2.0), Inches(11.6), Inches(2.1), "From farm to market,\nwithout the waste.", size=50, bold=True, color=WHITE, font=SERIF, spacing=1.0)
    text(s, MARGIN, Inches(3.95), Inches(10.8), Inches(0.8),
         "An AI coordination layer for African agriculture: supply, demand, verified prices, transport and proof of delivery in one shared record.",
         size=16, color=MUTED)
    stats = [("40%", "of harvest lost every season by Kwara farmers \u2014 NSPRI, Ilorin"),
             ("\u20a63.5tn", "Nigeria's annual post-harvest loss \u2014 BusinessDay, Sep 2024"),
             ("<10", "cold-chain hubs exist; ~300 needed \u2014 NSPRI / Daily Trust")]
    left = MARGIN
    for stat, caption in stats:
        card(s, left, Inches(5.0), Inches(3.72), Inches(1.7), "", caption, stat=stat)
        left += Inches(3.95)
    footer(s, "Reducing food waste. Connecting farmers. Feeding communities.", f"1 / {total}")

    s = blank(prs)
    eyebrow(s, "Research \u00b7 Nigeria")
    title(s, "Half the fresh food never reaches a plate")
    stats = [("~50%", "of fresh produce lost at post-harvest \u2014 USAID Mission Director, Apr 2024"),
             ("50%", "of all agricultural products lost along the supply chain \u2014 FAO specialist, Sep 2024"),
             ("45%", "of fruits and vegetables lost, versus 30% of cereals \u2014 cold-chain summit, 2024")]
    left = MARGIN
    for stat, caption in stats:
        card(s, left, Inches(2.6), Inches(3.72), Inches(1.85), "", caption, stat=stat)
        left += Inches(3.95)
    bullets(s, [
        "Perishables carry the loss: the Ministry of Agriculture and Food Security puts tubers, fruits and vegetables at 50\u201360%.",
        "The cause is post-farm: inadequate storage, poor handling and weak transport, not low production.",
    ], Inches(4.75), size=14)
    text(s, MARGIN, Inches(6.15), Inches(11.6), Inches(0.4),
         "Sources: Nairametrics 21 Apr 2024 \u00b7 Arise News 29 Sep 2024 \u00b7 BusinessDay 4 and 12 Sep 2024.", size=10.5, color=FAINT)
    footer(s, "National picture", f"2 / {total}")

    s = blank(prs)
    eyebrow(s, "Research \u00b7 Kwara State")
    title(s, "Ilorin's market queues are where tomatoes die")
    bullets(s, [
        "40% of every harvest is still lost in Kwara each season, despite storage research and training on the doorstep at NSPRI Ilorin.",
        "Transport dominates the margin: a tomato marketing study across Ilorin, Omu-Aran and Offa found transport cost the most critical constraint (p<0.05), then poor roads and seasonal price swings; market concentration is high (Gini 0.653).",
        "Fresh produce perishes in traffic: Mandate Market traders report recurring Oko-Olowo expressway gridlock destroying tomatoes, peppers and onions (Mar 2025).",
    ], Inches(2.5), size=14)
    card(s, MARGIN, Inches(5.35), Inches(11.63), Inches(0.95), "",
         "If solutions already exist, why are losses still happening? \u2014 NSPRI's own question. The missing piece is coordination: who needs this stock, today, at a price both sides can check.")
    text(s, MARGIN, Inches(6.4), Inches(11.6), Inches(0.3),
         "Sources: NFP Connects / NSPRI team \u00b7 IJAER tomato demand and marketing study, Kwara \u00b7 FreshFact 2 Mar 2025.", size=10, color=FAINT)
    footer(s, "Local evidence", f"3 / {total}")

    s = blank(prs)
    eyebrow(s, "The solution")
    title(s, "One coordination layer, five jobs")
    bullets(s, [
        "See real supply: live listings in Nigerian units, with grade, location and usable window.",
        "Match honestly: weighted, explained buyer-supplier scores, not a black box.",
        "Price with proof: every observation carries source, timestamp, confidence and staleness.",
        "Move it: costed transport with confirmed availability, consolidation and proof of delivery.",
        "Count what was saved: rescued produce only after delivery proof.",
    ], Inches(2.5), width=Inches(7.4), size=15)
    card(s, Inches(8.7), Inches(2.45), Inches(3.75), Inches(3.1), "AI does the busywork",
         "Eight agents \u2014 supply, demand, market, matching, logistics, quality, negotiation and risk \u2014 run in one LangGraph, then stop for human approval before any money moves.")
    text(s, MARGIN, Inches(5.85), Inches(11.6), Inches(0.4), "The AI proposes. A person commits.", size=13, bold=True, color=ACCENT)
    footer(s, "Product", f"4 / {total}")

    s = blank(prs)
    eyebrow(s, "How it works")
    title(s, "Ask in plain language, get an explained plan")
    steps = [("1 \u00b7 Capture", "Farmer lists 200 crates of tomato by web, voice or WhatsApp. Extraction asks for confirmation before saving."),
             ("2 \u00b7 Coordinate", "Agents pull real buyers, verified prices, distance and risk \u2014 every step timed and traceable."),
             ("3 \u00b7 Commit", "Farmer approves; orders are created once, stock reserved atomically, then payment, delivery and impact follow.")]
    left = MARGIN
    for heading, body in steps:
        card(s, left, Inches(2.55), Inches(3.72), Inches(1.9), heading, body)
        left += Inches(3.95)
    bullets(s, [
        "The live command centre shows each execution, tool call, token count and pending approval.",
        "Works without paid integrations: deterministic agent provider, sandbox payments, dry-run WhatsApp \u2014 all labelled.",
    ], Inches(4.75), size=14)
    footer(s, "Workflow", f"5 / {total}")

    s = blank(prs)
    eyebrow(s, "Demo")
    title(s, "200 crates, 48 hours, two buyers")
    bullets(s, [
        "LST-DEMO200: 200 crates of grade-A tomato at \u20a618,000 per crate, Ilorin West, 48 hours usable.",
        "Matching ranks buyer A at 98.9 and buyer B at 98.6, with the factor breakdown shown.",
        "Transport is costed and the task waits at awaiting approval.",
        "On approval: two orders, 100 crates each, \u20a61,827,000 each, stock reserved exactly once.",
    ], Inches(2.5), width=Inches(7.4), size=15)
    card(s, Inches(8.7), Inches(2.45), Inches(3.75), Inches(3.0), "Why it lands",
         "The same journey runs today from a browser and from the API. Nothing is a scripted screen: orders, reservations, agent executions and the impact ledger are database rows you can query afterwards.")
    footer(s, "End-to-end scenario", f"6 / {total}")

    s = blank(prs)
    eyebrow(s, "Proof")
    title(s, "Built and verified, not promised")
    stats = [("451", "backend tests passing, including concurrent reservations and replayed webhooks"),
             ("244", "API routes across 27 domain modules, OpenAPI documented"),
             ("20+", "role-aware screens, plus an offline-first Expo mobile app")]
    left = MARGIN
    for stat, caption in stats:
        card(s, left, Inches(2.6), Inches(3.72), Inches(1.95), "", caption, stat=stat)
        left += Inches(3.95)
    text(s, MARGIN, Inches(5.0), Inches(11.6), Inches(0.9),
         "Next: quality intelligence, risk signals, forecasting, WhatsApp and voice, and cold-storage screens \u2014 endpoints already live and labelled coming soon in the product.",
         size=13.5, color=MUTED)
    footer(s, "Verification", f"7 / {total}")

    credits_slide(prs, 8, total, "Thank you \u2014 and let's run the demo.")

    path = OUT / "AGROCONNECT-AI-8-slides.pptx"
    prs.save(path)
    return path, len(prs.slides._sldIdLst)


if __name__ == "__main__":
    full_path, full_count = full_deck()
    short_path, short_count = short_deck()
    for path, count in ((full_path, full_count), (short_path, short_count)):
        print(f"{path.name}: {count} slides, {path.stat().st_size} bytes")
