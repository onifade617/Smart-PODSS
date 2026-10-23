"""Builds docs/PODSS_User_Roles_Guide.pdf - a plain-language guide to who uses Smart PODSS."""

import sys
from datetime import date

from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    CondPageBreak, KeepTogether, ListFlowable, ListItem, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
    TableStyle,
)

OUT = sys.argv[1]

NAVY = colors.HexColor("#14335f")
BLUE = colors.HexColor("#1f5fbf")
LIGHT = colors.HexColor("#eef3fb")
LINE = colors.HexColor("#d5dbe5")
INK = colors.HexColor("#1b1f24")
MUTED = colors.HexColor("#5b6472")
TIP_BG = colors.HexColor("#fff6dc")
TIP_LINE = colors.HexColor("#e2b23c")

ss = getSampleStyleSheet()
base = ParagraphStyle("base", parent=ss["Normal"], fontName="Helvetica", fontSize=10.5, leading=15, textColor=INK)
small = ParagraphStyle("small", parent=base, fontSize=9, leading=12.5, textColor=MUTED)
h1 = ParagraphStyle("h1", parent=base, fontName="Helvetica-Bold", fontSize=18, leading=23, textColor=NAVY,
                    spaceBefore=4, spaceAfter=8)
h2 = ParagraphStyle("h2", parent=base, fontName="Helvetica-Bold", fontSize=13, leading=17, textColor=NAVY,
                    spaceBefore=10, spaceAfter=4)
h3 = ParagraphStyle("h3", parent=base, fontName="Helvetica-Bold", fontSize=10.5, leading=14, textColor=INK,
                    spaceBefore=6, spaceAfter=2)
cell = ParagraphStyle("cell", parent=base, fontSize=9, leading=12)
cell_b = ParagraphStyle("cellb", parent=cell, fontName="Helvetica-Bold")
cell_head = ParagraphStyle("cellh", parent=cell, fontName="Helvetica-Bold", textColor=colors.white)
cell_c = ParagraphStyle("cellc", parent=cell, alignment=TA_CENTER)
cell_hc = ParagraphStyle("cellhc", parent=cell_head, alignment=TA_CENTER)
cover_title = ParagraphStyle("ct", parent=base, fontName="Helvetica-Bold", fontSize=28, leading=34, textColor=NAVY)
cover_sub = ParagraphStyle("cs", parent=base, fontSize=14, leading=20, textColor=MUTED)


def P(text, style=base):
    return Paragraph(text, style)


def bullets(items, style=base):
    return ListFlowable([ListItem(P(t, style), leftIndent=12, bulletColor=BLUE) for t in items],
                        bulletType="bullet", start="•", leftIndent=14, bulletFontSize=9)


def box(flowables, bg=LIGHT, border=BLUE, width=None):
    t = Table([[flowables]], colWidths=[width or 170 * mm])
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), bg),
        ("LINEBEFORE", (0, 0), (0, -1), 3, border),
        ("LEFTPADDING", (0, 0), (-1, -1), 10), ("RIGHTPADDING", (0, 0), (-1, -1), 10),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))
    return t


def tip(text):
    return box([P(f"<b>Tip:</b> {text}", base)], bg=TIP_BG, border=TIP_LINE)


def grid(data, widths, header=True, zebra=True, pad=6):
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    style = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("GRID", (0, 0), (-1, -1), 0.5, LINE),
        ("LEFTPADDING", (0, 0), (-1, -1), pad), ("RIGHTPADDING", (0, 0), (-1, -1), pad),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]
    if header:
        style.append(("BACKGROUND", (0, 0), (-1, 0), NAVY))
    if zebra:
        for r in range(1 if header else 0, len(data)):
            if r % 2 == 0:
                style.append(("BACKGROUND", (0, r), (-1, r), colors.HexColor("#f6f8fb")))
    t.setStyle(TableStyle(style))
    return t


def chain_diagram():
    """The TBPM actor chain as six boxes joined by arrows, in two rows."""
    w, h = 170 * mm, 62 * mm
    d = Drawing(w, h)
    actors = [
        ("1. Cargo owner", "shares cargo details"),
        ("2. Shipping agent", "shares ship arrival time"),
        ("3. Terminal", "plans space, cranes, gates"),
        ("4. Truck operator", "books and sends trucks"),
        ("5. Customs & agencies", "inspect and release cargo"),
        ("6. Consignee", "receives the cargo"),
    ]
    bw, bh, gap = 50 * mm, 19 * mm, 10 * mm
    rows = [(h - bh - 2 * mm, actors[:3]), (2 * mm, actors[3:])]
    centres = []
    for y, row in rows:
        for i, (title, sub) in enumerate(row):
            x = i * (bw + gap)
            d.add(Rect(x, y, bw, bh, rx=6, ry=6, fillColor=LIGHT, strokeColor=BLUE, strokeWidth=1))
            d.add(String(x + bw / 2, y + bh - 8 * mm, title, fontName="Helvetica-Bold", fontSize=9.5,
                         fillColor=NAVY, textAnchor="middle"))
            d.add(String(x + bw / 2, y + 4.5 * mm, sub, fontName="Helvetica", fontSize=8,
                         fillColor=MUTED, textAnchor="middle"))
            centres.append((x, y))

    def arrow(x1, y1, x2, y2):
        d.add(Line(x1, y1, x2, y2, strokeColor=BLUE, strokeWidth=1.4))
        if y1 == y2:
            s = 1 if x2 > x1 else -1
            d.add(Polygon([x2, y2, x2 - s * 6, y2 + 3, x2 - s * 6, y2 - 3], fillColor=BLUE, strokeColor=BLUE))
        else:
            d.add(Polygon([x2, y2, x2 - 3, y2 + 6, x2 + 3, y2 + 6], fillColor=BLUE, strokeColor=BLUE))

    top_y = rows[0][0] + bh / 2
    bot_y = rows[1][0] + bh / 2
    arrow(bw, top_y, bw + gap, top_y)
    arrow(2 * bw + gap, top_y, 2 * (bw + gap), top_y)
    # down from box 3 to box 4 (box 4 sits under box 1, so route along the middle)
    mid_y = (rows[0][0] + rows[1][0] + bh) / 2
    x3 = 2 * (bw + gap) + bw / 2
    d.add(Line(x3, rows[0][0], x3, mid_y, strokeColor=BLUE, strokeWidth=1.4))
    d.add(Line(x3, mid_y, bw / 2, mid_y, strokeColor=BLUE, strokeWidth=1.4))
    arrow(bw / 2, mid_y, bw / 2, rows[1][0] + bh)
    arrow(bw, bot_y, bw + gap, bot_y)
    arrow(2 * bw + gap, bot_y, 2 * (bw + gap), bot_y)
    return d


def on_page(canvas, doc):
    canvas.saveState()
    if doc.page > 1:
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(MUTED)
        canvas.drawString(20 * mm, 12 * mm, "Smart PODSS  |  User roles guide")
        canvas.drawRightString(190 * mm, 12 * mm, f"Page {doc.page}")
        canvas.setStrokeColor(LINE)
        canvas.line(20 * mm, 16 * mm, 190 * mm, 16 * mm)
    canvas.restoreState()


ROLES = [
    {
        "name": "Operations Planner",
        "who": "Staff at the port or terminal who plan the day: how many trucks can come in, which gates are open, "
               "and how the yard and cranes are used.",
        "simple": "You are like the air-traffic controller of the terminal gate.",
        "does": [
            "Watches the <b>dashboard</b> for warnings about busy times (for example, \"too many trucks expected at 4pm\").",
            "Presses <b>Refresh forecast</b> to get the latest picture after new information arrives.",
            "Reads each <b>recommendation</b> and decides: <b>Accept</b>, <b>Accept with changes</b> (untick some trucks), "
            "or <b>Reject</b>. A short reason must be written every time.",
            "Records the gate, yard and equipment status (for example, \"one gate lane closed for repairs\").",
            "Checks the <b>KPI</b> page to see if waiting times are getting better.",
        ],
        "cannot": "Cannot approve new user accounts. Cannot change customs decisions.",
        "why": "This is the only role that can say \"yes\" to a change. The system only gives advice; the planner "
               "makes the call. Without the planner, warnings are seen but nothing is done about them, and "
               "trucks keep piling up at the gate.",
        "tip": "Always write a clear reason when you decide, such as \"Haulier cannot move slot today\". "
               "These reasons help the team improve the system later.",
    },
    {
        "name": "Truck Dispatcher",
        "who": "People at haulage companies who book trucks into the port and send drivers out.",
        "simple": "You make sure the right truck turns up at the right time.",
        "does": [
            "Uploads <b>truck bookings</b> (appointment times, truck plate numbers, which container to collect).",
            "Uploads <b>gate events</b>: when a truck arrived, went in, and came out.",
            "Checks the dashboard list <b>\"Trucks booked before cargo is collectable\"</b>, so drivers are not sent "
            "for containers that are not ready yet.",
            "Sees when a booking has been moved to a new time and tells the driver.",
        ],
        "cannot": "Cannot accept or reject recommendations. Cannot see the audit trail.",
        "why": "Truck times are the main input for the congestion warning. If bookings and gate times are missing or "
               "late, the system cannot tell when the gate will be busy, and drivers waste hours in queues.",
        "tip": "Upload changes as soon as they happen. A booking that is a few hours old may already be wrong.",
    },
    {
        "name": "Shipping Agent",
        "who": "People who work for, or on behalf of, a shipping line.",
        "simple": "You tell the port what is coming and when.",
        "does": [
            "Uploads <b>ship arrival times</b> (planned time, expected time, actual time) and ship status.",
            "Uploads <b>container details</b> from the ship's list (manifest): container number, size, owner, priority.",
            "Updates times quickly when a ship is early or late.",
        ],
        "cannot": "Cannot decide on recommendations or change truck bookings.",
        "why": "Everything starts with the ship. When the arrival time is wrong, the terminal plans the wrong day, "
               "cranes and space are not ready, and the cargo leaves the port later.",
        "tip": "If a ship's time changes by more than an hour or two, update it straight away.",
    },
    {
        "name": "Agency Liaison",
        "who": "A contact person for Customs and other government agencies.",
        "simple": "You pass on the agencies' answers. You do not make their decisions.",
        "does": [
            "Records the <b>clearance status</b> of each container: declaration pending, under inspection, "
            "on hold, or released.",
            "Can upload a simple file with just the container number and its new status.",
        ],
        "cannot": "Cannot release cargo. PODSS never makes customs or agency decisions. It only shows what the agency "
                  "has already decided.",
        "why": "A truck sent for a container that is still on hold makes a wasted trip and blocks the gate. Up-to-date "
               "clearance status lets the system warn dispatchers early and move those trucks to a later time.",
        "tip": "Update the status the moment the agency releases or holds a container.",
    },
    {
        "name": "Data Administrator",
        "who": "The person (or small team) who looks after the system and the data in it.",
        "simple": "You are the gatekeeper of the system itself.",
        "does": [
            "<b>Approves or rejects</b> new user requests and chooses the right role for each person.",
            "Makes sure every data source is <b>authorised</b> by its owner, and sets how long data is kept.",
            "Can upload any type of data, and fixes problems shown on the <b>Data quality</b> page "
            "(missing, out-of-date or conflicting records).",
            "Reviews the <b>audit trail</b>: the permanent record of who did what and when.",
            "Can refresh the forecast.",
        ],
        "cannot": "Cannot accept or reject recommendations. Cannot make someone else a Data Administrator "
                  "(only the system owner can, so no one can give themselves extra power).",
        "why": "Port data is sensitive. This role keeps the wrong people out, keeps the data clean, and makes sure "
               "every action can be traced. Bad data means bad advice.",
        "tip": "Give each person the smallest role that lets them do their job. A cargo owner who only "
               "needs to look should be a Viewer.",
    },
    {
        "name": "Viewer",
        "who": "Cargo owners, importers, consignees, managers and observers who need to see what is happening but do "
               "not change anything.",
        "simple": "You can look at everything, but not touch.",
        "does": [
            "Sees the dashboard: busy times, cargo readiness and ships arriving.",
            "Looks up a container to see if it is ready and released for pickup.",
            "Reads the KPI page to follow how the port is performing.",
        ],
        "cannot": "Cannot upload data, run forecasts, make decisions or see the audit trail.",
        "why": "Cargo owners plan their own deliveries and staff around the port. Seeing the same picture as the port "
               "helps them plan pickups and stops endless phone calls asking \"is my container ready?\".",
        "tip": "If you see something that looks wrong, tell the Data Administrator. Do not just ignore it.",
    },
]

Y, N = "Yes", "-"
MATRIX = [
    ("See the dashboard, ships, cargo, trucks and KPIs", [Y, Y, Y, Y, Y, Y]),
    ("Upload gate, yard and equipment status", [Y, N, N, N, Y, N]),
    ("Upload truck bookings and gate times", [N, Y, N, N, Y, N]),
    ("Upload ship arrival times", [N, N, Y, N, Y, N]),
    ("Upload container details", [N, N, Y, Y, Y, N]),
    ("Refresh the congestion forecast", [Y, N, N, N, Y, N]),
    ("Accept, change or reject recommendations", [Y, N, N, N, N, N]),
    ("See the audit trail", [Y, N, N, N, Y, N]),
    ("Approve new user accounts", [N, N, N, N, Y, N]),
]
ROLE_SHORT = ["Planner", "Dispatcher", "Shipping agent", "Agency liaison", "Data admin", "Viewer"]

GLOSSARY = [
    ("Congestion", "Too many trucks trying to use the gate at the same time, so queues build up."),
    ("Time window", "A block of time, usually 4 hours (for example 12:00-16:00). Busyness is checked per window."),
    ("Capacity", "How many trucks the gate can handle in a window, given the lanes open and machines working."),
    ("Utilisation", "Expected trucks divided by capacity. 100% means exactly full; above that, queues form."),
    ("Forecast", "The system's estimate of how busy each window will be, based on bookings and simple rules."),
    ("Recommendation", "A suggested action, such as moving some truck bookings to a quieter time. Advice only."),
    ("Collectable", "A container that is ready in the yard and released by the agencies, so a truck can take it."),
    ("Turnaround time", "How long a truck spends at the port, from arriving to driving out."),
    ("Gate-in / gate-out", "The moments a truck enters and leaves the terminal."),
    ("Stale data", "Information that has not been updated for too long, so it may no longer be true."),
    ("Audit trail", "A permanent record of who did what and when. It cannot be edited."),
    ("Shadow mode", "A trial setting where decisions are recorded but nothing actually changes."),
    ("Synthetic data", "Made-up sample data used for demonstrations. Never treat it as real results."),
]


def build():
    doc = SimpleDocTemplate(OUT, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm,
                            bottomMargin=22 * mm, title="Smart PODSS - User Roles Guide",
                            author="Smart PODSS project team", subject="Who uses Smart PODSS and why each role matters")
    s = []

    # Cover
    s += [Spacer(1, 45 * mm), P("Smart PODSS", ParagraphStyle("k", parent=base, fontSize=12, textColor=BLUE,
                                                                fontName="Helvetica-Bold")),
          Spacer(1, 4), P("Who uses it, what they do,<br/>and why each role matters", cover_title),
          Spacer(1, 10), P("A simple guide to the user roles of the Smart Port Operations Decision Support System",
                           cover_sub),
          Spacer(1, 25 * mm),
          box([P("<b>In one sentence:</b> Smart PODSS helps everyone at the port see busy times coming, suggests "
                 "ways to avoid long truck queues, and lets the right person decide what to do.")]),
          Spacer(1, 50 * mm),
          P(f"Version 1.0  |  {date.today():%d %B %Y}", small),
          P("Scope: port operations only. No banking, payment, financing or other money features.", small),
          PageBreak()]

    # 1. What is it
    s += [P("1. What is Smart PODSS?", h1),
          P("Think of the port as a busy road junction. Ships bring containers, the terminal stores them, and trucks "
            "come to collect them. When too many trucks arrive at once, or arrive for containers that are not ready, "
            "long queues form. Drivers wait for hours, roads around the port get blocked, and cargo leaves late."),
          Spacer(1, 6),
          P("Smart PODSS is a shared screen that everyone involved can look at. It does three simple things:"),
          bullets([
              "<b>Shows</b> what is happening now: ships, containers, trucks, gate queues.",
              "<b>Warns</b> when a time of day is likely to get too busy.",
              "<b>Suggests</b> what to do, for example moving some truck bookings to a quieter time. "
              "A person then decides whether to do it.",
          ]),
          Spacer(1, 8),
          box([P("<b>Important:</b> the system gives advice. People make decisions. Nothing changes until an "
                 "authorised person says yes, and every decision is written down with a reason.")]),
          Spacer(1, 6),
          P("2. How the work flows between people", h2),
          P("Cargo passes through many hands. Each person holds a piece of the information that the others need:"),
          Spacer(1, 6), chain_diagram(), Spacer(1, 6),
          P("When one of these people shares information late, or not at all, everyone after them is affected. "
            "Smart PODSS brings all the pieces together in one place. That only works if each person plays their "
            "part, which is why the roles below matter.", base),
          PageBreak()]

    # 3. Roles at a glance
    rows = [[P("Role", cell_head), P("Who this usually is", cell_head), P("Main job in the app", cell_head)]]
    main_job = {
        "Operations Planner": "Watches warnings and approves, changes or rejects suggested actions.",
        "Truck Dispatcher": "Shares truck bookings and gate times.",
        "Shipping Agent": "Shares ship arrival times and container lists.",
        "Agency Liaison": "Shares customs and agency clearance status.",
        "Data Administrator": "Approves users, keeps data clean and safe, checks the audit trail.",
        "Viewer": "Looks at the information to plan their own work.",
    }
    for r in ROLES:
        rows.append([P(r["name"], cell_b), P(r["who"].split(":")[0], cell), P(main_job[r["name"]], cell)])
    s += [P("3. The six roles at a glance", h1),
          P("Every person who uses Smart PODSS has <b>one role</b>. The role decides what they can see and do. "
            "This keeps sensitive information safe and makes it clear who is responsible for what."),
          Spacer(1, 8), grid(rows, [36 * mm, 70 * mm, 64 * mm]), Spacer(1, 14)]

    head = [P("What you can do", cell_head)] + [P(n, cell_hc) for n in ROLE_SHORT]
    mrows = [head] + [[P(task, cell)] + [P(v, cell_c) for v in vals] for task, vals in MATRIX]
    s += [KeepTogether([P("Who can do what", h2), grid(mrows, [50 * mm] + [20 * mm] * 6, pad=3),
                        Spacer(1, 4), P("\"-\" means the role cannot do this.", small)]),
          PageBreak()]

    # 4. Each role
    s += [P("4. Each role explained", h1),
          P("For each role: who it is for, what they do in the app, what they cannot do, and why it matters.")]
    for i, r in enumerate(ROLES, start=1):
        block = [
            P(f"4.{i}  {r['name']}", h2),
            P(f"<i>{r['simple']}</i>", ParagraphStyle("q", parent=base, textColor=BLUE)),
            P("Who this is", h3), P(r["who"]),
            P("What you do in Smart PODSS", h3), bullets(r["does"]),
            P("What you cannot do", h3), P(r["cannot"]),
            Spacer(1, 4),
            KeepTogether([box([P(f"<b>Why this role matters:</b> {r['why']}")]), Spacer(1, 4), tip(r["tip"])]),
            Spacer(1, 6),
        ]
        s += [CondPageBreak(95 * mm), *block]
    s.append(PageBreak())

    # 5. A day together
    steps = [
        ("08:00", "Shipping Agent", "Updates the arrival time of a ship that is running late."),
        ("09:00", "Truck Dispatcher", "Uploads today's truck bookings. Many hauliers have booked 16:00-20:00."),
        ("09:15", "Agency Liaison", "Records that 20 containers are still under customs inspection."),
        ("09:30", "Operations Planner", "Records that one gate lane is closed for repairs, then refreshes the forecast."),
        ("09:31", "Smart PODSS", "Warns: 16:00-20:00 is expected at 131% of gate capacity. 21 trucks are booked for "
                                 "containers that are not yet collectable."),
        ("09:31", "Smart PODSS", "Suggests: (1) move the 21 trucks with uncollectable containers to a later window; "
                                 "(2) move some ready, normal-priority bookings to the quieter 20:00 window."),
        ("09:45", "Operations Planner", "Accepts suggestion 1. Accepts suggestion 2 but unticks three trucks whose "
                                        "haulier cannot change. Writes a reason for each decision."),
        ("10:00", "Truck Dispatcher", "Sees the new times and informs the drivers."),
        ("Later", "Viewer (cargo owner)", "Checks that their container is ready before arranging delivery staff."),
        ("Next week", "Everyone", "The KPI page shows whether queues and waiting times went down."),
    ]
    trows = [[P("When", cell_head), P("Who", cell_head), P("What happens", cell_head)]]
    trows += [[P(a, cell_b), P(b, cell), P(c, cell)] for a, b, c in steps]
    s += [P("5. How everyone works together: an example day", h1),
          P("Here is how the roles fit together on a busy day. (This example uses made-up numbers.)"),
          Spacer(1, 8), grid(trows, [20 * mm, 38 * mm, 112 * mm]), Spacer(1, 10),
          box([P("<b>Notice:</b> no single person could have prevented the 16:00 rush alone. The shipping agent, "
                 "dispatcher, agency liaison and planner each supplied one piece. The system put the pieces "
                 "together, and the planner made the final decision.")])]

    # 6. Getting access
    s += [Spacer(1, 8), CondPageBreak(90 * mm), P("6. How to get access", h1),
          ListFlowable([
              ListItem(P("Open Smart PODSS and click <b>Request access</b> on the sign-in page.")),
              ListItem(P("Fill in your name, work email, organisation and job title.")),
              ListItem(P("Choose the role that matches your job, and say in a sentence why you need access.")),
              ListItem(P("Choose a username and password, then press <b>Send request</b>.")),
              ListItem(P("A <b>Data Administrator</b> checks your details. They may give you a different role if "
                         "it fits your job better.")),
              ListItem(P("Once approved, sign in. If you try before approval, the sign-in page tells you your "
                         "request is still waiting.")),
          ], bulletType="1", leftIndent=16, bulletFontName="Helvetica-Bold", bulletColor=BLUE),
          Spacer(1, 6),
          P("Why not open sign-up? Port information is sensitive, and some roles can change real truck bookings. "
            "Checking every person first keeps the system safe and makes every action traceable.", base)]

    # 7. Golden rules
    s += [CondPageBreak(80 * mm), P("7. Golden rules for everyone", h1),
          bullets([
              "<b>Keep your information up to date.</b> Old information gives wrong warnings.",
              "<b>The system advises; people decide.</b> Nothing changes without an authorised person's approval.",
              "<b>Always give a reason</b> when you accept, change or reject something.",
              "<b>Only the agencies release cargo.</b> Smart PODSS just shows their decision.",
              "<b>No money in this system.</b> It has no payments, fees, banking or financing.",
              "<b>Protect your account.</b> Do not share your password; each person needs their own login.",
              "<b>Report problems.</b> If something looks wrong, tell the Data Administrator.",
              "<b>Demo data is not real.</b> A yellow banner shows when sample data is in use.",
          ], ParagraphStyle("gr", parent=base, spaceAfter=3)),
          Spacer(1, 10), CondPageBreak(120 * mm)]

    # 8. Glossary
    grows = [[P("Word", cell_head), P("What it means", cell_head)]]
    grows += [[P(a, cell_b), P(b, cell)] for a, b in GLOSSARY]
    s += [P("8. Simple glossary", h1), grid(grows, [40 * mm, 130 * mm])]

    doc.build(s, onFirstPage=on_page, onLaterPages=on_page)


build()
