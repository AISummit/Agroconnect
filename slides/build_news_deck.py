"""Build the 8-slide deck with real news headlines + photographs on the first
three slides (three references per slide).

    .venv/bin/python slides/build_news_deck.py

Writes slides/AGROCONNECT-AI-8-slides.pptx (overwrites the text-only version).
Images live in slides/assets/ and are downloaded from the cited publisher.
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches, Pt

from build_pptx import (  # shared brand shell
    ACCENT,
    BODY,
    CARD,
    FAINT,
    H,
    LINE,
    MARGIN,
    MUTED,
    SANS,
    SERIF,
    W,
    WHITE,
    blank,
    bullets,
    card,
    credits_slide,
    eyebrow,
    footer,
    text,
    title,
)
from pptx import Presentation
from pptx.dml.color import RGBColor

SIDE = RGBColor(0x0A, 0x2A, 0x1A)
TILE = RGBColor(0x0B, 0x2D, 0x1B)

ASSETS = Path(__file__).resolve().parent / "assets"
TOTAL = 8


NEWS = {
    "slide1": [
        ("bd-3-5trn.jpg", "Annual N3.5trn post-harvest loss swallows five-year agric budget", "BusinessDay \u00b7 4 Sep 2024"),
        ("naira-usaid-50.jpg", "Post-harvest losses for fresh produce at almost 50% in Nigeria \u2014 USAID", "Nairametrics \u00b7 21 Apr 2024"),
        ("bd-coldchain.jpg", "Nigeria can tackle N3.5trn post-harvest losses with effective cold chain", "BusinessDay \u00b7 12 Sep 2024"),
    ],
    "slide2": [
        ("bd-tomato-prices.jpg", "Easter: rising prices of tomato and pepper squeeze consumers (big basket +71%)", "BusinessDay \u00b7 18 Apr 2025"),
        ("star-tuta-absoluta.png", "Tomato farmers hit hard as pest outbreak costs Nigeria N1.3bn", "TheStar \u00b7 10 May 2025"),
        ("independent-luxury.jpg", "Again, tomatoes are now luxury in Nigerian kitchens", "Independent \u00b7 26 Jun 2025"),
    ],
    "slide3": [
        ("freshfact-okolowo.jpg", "Tomatoes, peppers and onions sellers count losses as Oko-Olowo expressway stays gridlocked", "FreshFact \u00b7 Ilorin \u00b7 2 Mar 2025"),
        ("nfp-40pc.jpg", "Kwara farmers were still losing 40 per cent of their harvest every season", "NFP Connects / NSPRI Ilorin \u00b7 2026"),
        ("dailytrust-silos.png", "Nigeria needs 300 storage facilities to address post-harvest losses \u2014 NSPRI", "Daily Trust \u00b7 NSPRI \u00b7 21 Apr 2024"),
    ],
}


def cover_picture(slide, name: str, left, top, width, height):
    path = ASSETS / name
    with Image.open(path) as image:
        iw, ih = image.size
    target = width / height
    source = iw / ih
    picture = slide.shapes.add_picture(str(path), left, top, width=width, height=height)
    if source > target:  # wider than the frame: crop the sides
        fraction = (1 - (target / source)) / 2
        picture.crop_left = fraction
        picture.crop_right = fraction
    elif source < target:  # taller than the frame: crop top and bottom
        fraction = (1 - (source / target)) / 2
        picture.crop_top = fraction
        picture.crop_bottom = fraction
    return picture


def news_card(slide, left, top, width, height, image_name, headline, source):
    shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, width, height)
    shape.adjustments[0] = 0.05
    shape.fill.solid()
    shape.fill.fore_color.rgb = CARD
    shape.line.color.rgb = LINE
    shape.line.width = Pt(0.75)
    shape.shadow.inherit = False

    pad = Inches(0.12)
    image_height = height * 0.52
    cover_picture(slide, image_name, left + pad, top + pad, width - 2 * pad, image_height)

    text(slide, left + pad, top + pad + image_height + Inches(0.1), width - 2 * pad, Inches(0.9),
         headline, size=10.5, bold=True, color=WHITE, spacing=1.06)
    text(slide, left + pad, top + height - Inches(0.33), width - 2 * pad, Inches(0.25),
         source, size=7.5, color=ACCENT)


def three_news(slide, key: str, top):
    gap = Inches(0.22)
    width = (Inches(11.63) - 2 * gap) / 3
    for index, (image_name, headline, source) in enumerate(NEWS[key]):
        left = MARGIN + index * (width + gap)
        news_card(slide, left, top, width, Inches(2.95), image_name, headline, source)


def build() -> Path:
    prs = Presentation()
    prs.slide_width, prs.slide_height = W, H

    # 1 - title + the national picture
    s = blank(prs)
    eyebrow(s, "AGROCONNECT AI  \u00b7  Kwara State, Nigeria", top=Inches(0.55))
    text(s, MARGIN, Inches(0.92), Inches(11.6), Inches(1.05), "From farm to market, without the waste.",
         size=34, bold=True, color=WHITE, font=SERIF, spacing=1.0)
    text(s, MARGIN, Inches(1.95), Inches(11.2), Inches(0.5),
         "An AI coordination layer for African agriculture \u2014 and the news that makes it urgent.",
         size=13.5, color=MUTED)
    three_news(s, "slide1", Inches(2.55))
    footer(s, "Headlines and photographs are the publishers' own; each card names outlet and date.", f"1 / {TOTAL}")

    # 2 - national losses and price shock
    s = blank(prs)
    eyebrow(s, "In the news \u00b7 Nigeria")
    title(s, "Half the fresh food is lost after harvest", size=31)
    three_news(s, "slide2", Inches(2.35))
    text(s, MARGIN, Inches(5.55), Inches(11.6), Inches(0.6),
         "Loss is post-farm \u2014 storage, handling, transport \u2014 and it shows up as price: a big basket of tomatoes rose 71% between January and April 2025.",
         size=12, color=MUTED)
    footer(s, "Sources: BusinessDay \u00b7 Nairametrics \u00b7 TheStar \u00b7 Independent (photographs reproduced with outlet credit)", f"2 / {TOTAL}")

    # 3 - Kwara evidence
    s = blank(prs)
    eyebrow(s, "In the news \u00b7 Kwara State")
    title(s, "In Kwara, 40% of every harvest is still lost", size=31)
    three_news(s, "slide3", Inches(2.35))
    text(s, MARGIN, Inches(5.55), Inches(11.6), Inches(0.6),
         "Transport is the top constraint on Kwara tomato margins (IJAER study across Ilorin, Omu-Aran and Offa); NSPRI's 300-hub estimate is national, with its institute based in Ilorin.",
         size=11.5, color=MUTED)
    footer(s, "Sources: FreshFact \u00b7 NFP Connects / NSPRI Ilorin \u00b7 Daily Trust / NSPRI \u00b7 IJAER", f"3 / {TOTAL}")

    # 4 - AGROCONNECT brand slide (immediately after the three news slides)
    s = blank(prs)
    eyebrow(s, "Introducing")
    text(s, MARGIN, Inches(0.98), Inches(11.6), Inches(0.9), "AGROCONNECT AI",
         size=46, bold=True, color=WHITE, font=SERIF, spacing=1.0)
    text(s, MARGIN, Inches(1.86), Inches(11.3), Inches(0.5),
         "Coordination infrastructure for African agriculture — supply, demand, prices, transport and proof in one shared record.",
         size=13.5, color=MUTED)
    headings = [
        ("Supply & demand", "Live listings and buyer requests in Nigerian units, with grade, location and usable window."),
        ("Verified prices", "Every observation carries source, timestamp, confidence and staleness. No invented numbers."),
        ("Explainable matching", "Weighted scores with the factor breakdown, so a farmer sees why a buyer ranked first."),
        ("Logistics & proof", "Costed transport with confirmed availability, consolidation and proof of delivery."),
        ("Food-loss prevention", "Remaining usable hours, urgency class, and rescued produce only after delivery proof."),
        ("AI with approvals", "Eight agents coordinate the busywork, then stop. The farmer commits before money moves."),
    ]
    for index, (heading, body) in enumerate(headings):
        col, row = index % 3, index // 3
        card(s, MARGIN + col * Inches(3.95), Inches(2.62) + row * Inches(1.72), Inches(3.72), Inches(1.55), heading, body)
    text(s, MARGIN, Inches(6.2), Inches(11.6), Inches(0.35),
         "One record per trade: listing → match → quote → order → payment → delivery → verified impact.",
         size=11.5, color=ACCENT)
    footer(s, "AGROCONNECT AI", f"4 / {TOTAL}")

    # 5 - the interface: a mock of the real app shell with available functions
    s = blank(prs)
    eyebrow(s, "The interface")
    title(s, "Inside AGROCONNECT: everything in one place", size=27)

    frame = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.85), Inches(1.95), Inches(11.63), Inches(4.2))
    frame.adjustments[0] = 0.03
    frame.fill.solid()
    frame.fill.fore_color.rgb = CARD
    frame.line.color.rgb = LINE
    frame.line.width = Pt(0.75)
    frame.shadow.inherit = False

    side = s.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.85), Inches(1.95), Inches(2.6), Inches(4.2))
    side.fill.solid()
    side.fill.fore_color.rgb = SIDE
    side.line.fill.background()
    side.shadow.inherit = False

    nav = ["Farmer dashboard", "Marketplace", "Create listing", "Demand board", "Quotes", "Orders",
           "Logistics", "Market intelligence", "Food loss", "Impact", "AI assistant", "Command centre",
           "Notifications", "Settings"]
    text(s, Inches(1.05), Inches(2.1), Inches(2.3), Inches(0.3), "AGROCONNECT AI", size=9, bold=True, color=WHITE)
    text(s, Inches(1.05), Inches(2.45), Inches(2.25), Inches(3.5), "\n".join(nav), size=7.8, color=MUTED, spacing=1.42)

    text(s, Inches(3.7), Inches(2.1), Inches(8.4), Inches(0.3), "AVAILABLE TODAY", size=9, bold=True, color=ACCENT)
    features = [
        ("Live marketplace", "Search, filters, radius, sort"),
        ("Listing wizard", "Nigerian units, grade, photos, dates"),
        ("Demand board", "Buyer requests and recurring orders"),
        ("Quotes", "Offer, counter, accept, history"),
        ("Orders", "Atomic reservation, invoice, timeline"),
        ("Matching", "Ranked and explained, re-run safe"),
        ("Logistics", "Costed trips, availability windows"),
        ("Food loss", "Urgency, storage and buyer actions"),
        ("AI + approvals", "Eight agents, a human commits"),
    ]
    for index, (heading, line) in enumerate(features):
        col, row = index % 3, index // 3
        left = Inches(3.7) + col * Inches(2.78)
        top = Inches(2.45) + row * Inches(1.22)
        tile = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, Inches(2.6), Inches(1.04))
        tile.adjustments[0] = 0.08
        tile.fill.solid()
        tile.fill.fore_color.rgb = TILE
        tile.line.color.rgb = LINE
        tile.line.width = Pt(0.5)
        tile.shadow.inherit = False
        text(s, left + Inches(0.12), top + Inches(0.12), Inches(2.36), Inches(0.26), heading, size=9.5, bold=True, color=WHITE)
        text(s, left + Inches(0.12), top + Inches(0.44), Inches(2.36), Inches(0.5), line, size=7.8, color=MUTED, spacing=1.05)

    footer(s, "Every screen calls real API routes, with loading, empty and error states.", f"5 / {TOTAL}")

    # 6 - functions and uses across the platform
    s = blank(prs)
    eyebrow(s, "Functions and uses")
    title(s, "What the platform does, end to end", size=28)
    funcs = [
        ("Profiles & verification", "Farmer, buyer, transporter, storage and co-op profiles, audited verification."),
        ("Listings & images", "Publish produce with grade, unit, price, dates and photos."),
        ("Search & discovery", "Query, crop, state, LGA, grade, price, radius and sort."),
        ("Demand & recurrence", "Buyer requirements, budget windows and recurring templates."),
        ("Explainable matching", "Weighted scores with factor breakdown and decision history."),
        ("Quotes", "Offer, counter and accept chains with full history."),
        ("Orders", "Atomic stock reservation, transitions, invoice and receipt."),
        ("Payments", "Initiation, signature-verified webhooks and refunds."),
        ("Logistics & proof", "Costed trips, assignment, tracking, proof of delivery."),
        ("Disputes", "Open, review and resolve with evidence attached."),
        ("Notifications", "In-app, SMS, email, WhatsApp and push with preferences."),
        ("Admin & audit", "Users, moderation, config, support tickets, audit trail."),
    ]
    for index, (heading, body) in enumerate(funcs):
        col, row = index % 4, index // 4
        card(s, MARGIN + col * Inches(3.0), Inches(2.2) + row * Inches(1.58), Inches(2.78), Inches(1.42), heading, body)
    footer(s, "All twelve areas are live, role-gated and covered by tests.", f"6 / {TOTAL}")

    # 7 - upcoming features (endpoints already live)
    s = blank(prs)
    eyebrow(s, "Roadmap")
    title(s, "Coming soon: in the API today, screens next", size=27)
    upcoming = [
        ("Quality intelligence", "Vision-assisted grading triage, labelled visual only.", "POST /quality/assess"),
        ("Risk & fraud signals", "Duplicate, outlier and payment rules for human review.", "POST /risk/scan"),
        ("Forecast studio", "Supply, demand and price projections with metrics.", "POST /forecast/run"),
        ("WhatsApp & voice", "List by talking in English or Yoruba; confirm before saving.", "POST /whatsapp/voice"),
        ("Cold storage", "Verified capacity reserved by the kilogram-day.", "POST /storage/providers/{id}/reserve"),
    ]
    for index, (heading, body, endpoint) in enumerate(upcoming):
        col, row = index % 3, index // 3
        left = MARGIN + col * Inches(3.95)
        top = Inches(2.25) + row * Inches(1.95)
        box = s.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, Inches(3.72), Inches(1.75))
        box.adjustments[0] = 0.07
        box.fill.solid()
        box.fill.fore_color.rgb = CARD
        box.line.color.rgb = LINE
        box.line.width = Pt(0.75)
        box.shadow.inherit = False
        text(s, left + Inches(0.18), top + Inches(0.16), Inches(3.36), Inches(0.3), heading, size=12, bold=True, color=WHITE)
        text(s, left + Inches(0.18), top + Inches(0.5), Inches(3.36), Inches(0.7), body, size=9.5, color=BODY, spacing=1.1)
        text(s, left + Inches(0.18), top + Inches(1.32), Inches(3.36), Inches(0.3), endpoint, size=8, color=ACCENT)
    text(s, MARGIN, Inches(6.15), Inches(11.6), Inches(0.35),
         "Each preview endpoint is callable now and labelled coming soon in the product.", size=11.5, color=MUTED)
    footer(s, "Roadmap", f"7 / {TOTAL}")

    # 8 - credits
    credits_slide(prs, 8, TOTAL, "Thank you \u2014 and let's run the demo.")

    path = Path(__file__).resolve().parent / "AGROCONNECT-AI-8-slides.pptx"
    prs.save(path)
    print(f"{path.name}: {len(prs.slides._sldIdLst)} slides, {path.stat().st_size} bytes")
    return path


if __name__ == "__main__":
    build()
