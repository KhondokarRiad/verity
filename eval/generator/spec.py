"""Ground-truth invoice specifications (the labels of the evaluation dataset)."""

from __future__ import annotations

import random
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from faker import Faker

CATALOG = [
    ("Ergonomic office chair", 80, 450), ("Standing desk (electric)", 250, 900), ("27\" LED monitor", 140, 520),
    ("Wireless keyboard and mouse set", 25, 120), ("Laser printer toner cartridge", 35, 160), ("A4 copy paper (box of 5 reams)", 18, 45),
    ("Cloud hosting - monthly plan", 50, 1200), ("Software license - annual subscription", 99, 2400), ("IT support (hourly)", 45, 150),
    ("Network switch 24-port", 120, 650), ("Website maintenance retainer", 300, 2500), ("Security audit", 1500, 9000),
    ("Consulting services", 90, 250), ("Project management (hourly)", 60, 180), ("UX design workshop", 800, 4000),
    ("Catering - team lunch", 120, 900), ("Courier delivery", 8, 60), ("Freight shipping (pallet)", 90, 600),
    ("Industrial cleaning service", 150, 1100), ("Electricity usage", 200, 3000), ("Office rent", 1200, 9000),
    ("Marketing campaign - social media", 500, 5000), ("Printing - brochures (1000 pcs)", 180, 900), ("Legal advisory", 200, 450),
    ("Accounting services", 150, 900), ("Steel bolts M8 (box of 100)", 6, 25), ("Copper cable 2.5mm (100m)", 60, 180),
    ("Safety helmets", 12, 40), ("Laptop 14\" business", 650, 1900), ("Smartphone mid-range", 220, 700),
    ("Conference room booking", 75, 400), ("Translation services (per page)", 15, 60), ("Data backup storage (1TB)", 10, 90),
    ("Coffee beans 1kg", 14, 38), ("Water dispenser rental", 20, 80), ("Training session", 300, 2500),
    ("Annual maintenance contract", 600, 6000), ("Hardware installation", 80, 400), ("Paint (20L bucket)", 45, 120),
    ("LED light panels", 25, 90),
]

CURRENCY_PROFILE = {
    # currency: (faker locale, tax label, tax rates, date order, number style, symbol)
    "USD": ("en_US", "Sales Tax", [Decimal("0.0725"), Decimal("0.08"), Decimal("0.06"), Decimal("0.0875")], "mdy", "us", "$"),
    "EUR": ("de_DE", "VAT", [Decimal("0.19"), Decimal("0.07"), Decimal("0.21"), Decimal("0.20")], "dmy", "eu", "€"),
    "GBP": ("en_GB", "VAT", [Decimal("0.20"), Decimal("0.05")], "dmy", "us", "£"),
    "INR": ("en_IN", "GST", [Decimal("0.18"), Decimal("0.12"), Decimal("0.05")], "dmy", "in", "₹"),
    "BDT": ("en_US", "VAT", [Decimal("0.15"), Decimal("0.075")], "dmy", "us", "Tk"),
    "AUD": ("en_AU", "GST", [Decimal("0.10")], "dmy", "us", "A$"),
    "CAD": ("en_CA", "GST", [Decimal("0.05"), Decimal("0.13")], "ymd", "us", "C$"),
}

TWO = Decimal("0.01")


def q2(v: Decimal) -> Decimal:
    return v.quantize(TWO, rounding=ROUND_HALF_UP)


@dataclass
class Party:
    name: str
    address: list[str]
    tax_id: str | None = None
    email: str | None = None
    phone: str | None = None


@dataclass
class Item:
    description: str
    quantity: Decimal | None
    unit_price: Decimal | None
    amount: Decimal


@dataclass
class InvoiceSpec:
    number: str
    issue_date: date
    due_date: date | None
    supplier: Party
    customer: Party | None
    currency: str
    items: list[Item]
    subtotal: Decimal | None
    tax_rate: Decimal | None
    tax: Decimal | None
    total: Decimal
    tax_label: str = "Tax"
    date_order: str = "dmy"
    number_style: str = "us"
    symbol: str = "$"
    template: str = "classic"
    injected: list[str] = field(default_factory=list)  # e.g. ["total_mismatch"]
    show_qty: bool = True

    def label(self) -> dict:
        """Ground truth as the extractor should report it (printed values)."""
        return {
            "invoice_number": self.number,
            "invoice_date": self.issue_date.isoformat(),
            "due_date": self.due_date.isoformat() if self.due_date else None,
            "supplier_name": self.supplier.name,
            "customer_name": self.customer.name if self.customer else None,
            "subtotal": _s(self.subtotal),
            "tax": _s(self.tax),
            "total": _s(self.total),
            "currency": self.currency,
            "line_items": [
                {"description": i.description, "quantity": _s(i.quantity), "unit_price": _s(i.unit_price), "amount": _s(i.amount)}
                for i in self.items
            ],
            "injected": list(self.injected),
            "template": self.template,
        }


def _s(v: Decimal | None) -> str | None:
    return None if v is None else format(v, "f")


def _company(fake: Faker, rng: random.Random) -> str:
    base = fake.company()
    base = base.replace(",", "").strip()
    suffixes = ["Ltd", "LLC", "Inc.", "GmbH", "Limited", "Corporation", "Co.", "Pvt Ltd", "Solutions", "Group"]
    if not any(s.lower().rstrip(".") in base.lower() for s in ["ltd", "llc", "inc", "gmbh", "plc", "group", "co"]):
        base = f"{base} {rng.choice(suffixes)}"
    return base[:60]


def _party(fake: Faker, rng: random.Random, with_tax: bool = True) -> Party:
    addr = fake.address().replace("\n", ", ").split(", ")
    return Party(
        name=_company(fake, rng),
        address=[a for a in addr if a][:3],
        tax_id=(f"{rng.choice(['GB', 'DE', 'US', 'IN'])}{rng.randint(100000000, 999999999)}" if with_tax else None),
        email=f"billing@{fake.domain_name()}",
        phone=fake.phone_number(),
    )


def make_invoice(seed: int, template: str, *, currency: str | None = None, n_items: int | None = None,
                 inject_error: bool = False, drop_customer: bool = False, no_tax: bool = False,
                 qty_column: bool = True) -> InvoiceSpec:
    rng = random.Random(seed)
    currency = currency or rng.choice(list(CURRENCY_PROFILE))
    locale, tax_label, rates, date_order, number_style, symbol = CURRENCY_PROFILE[currency]
    fake = Faker(locale)
    fake.seed_instance(seed)
    supplier = _party(fake, rng)
    customer = None if drop_customer else _party(fake, rng, with_tax=rng.random() < 0.5)
    n_items = n_items or rng.randint(1, 7)
    items: list[Item] = []
    for _ in range(n_items):
        desc, lo, hi = rng.choice(CATALOG)
        price = q2(Decimal(str(rng.uniform(lo, hi))))
        if currency in ("INR", "BDT"):
            price = q2(price * Decimal(rng.choice([45, 80, 90])))
        qty = Decimal(rng.choice([1, 1, 1, 2, 3, 4, 5, 10, 12, 20])) if qty_column else Decimal(1)
        items.append(Item(desc, qty if qty_column else None, price if qty_column else None, q2(qty * price)))
    subtotal = q2(sum((i.amount for i in items), Decimal(0)))
    rate = None if no_tax else rng.choice(rates)
    tax = None if rate is None else q2(subtotal * rate)
    total = subtotal + (tax or Decimal(0))
    injected: list[str] = []
    if inject_error:
        total = total + q2(Decimal(rng.choice([10, 25, 100, 0.5, 1])))
        injected.append("total_mismatch")
    year = rng.choice([2024, 2025, 2025, 2026])
    issue = date(year, rng.randint(1, 10 if year == 2026 else 12), rng.randint(1, 28))  # no future-dated invoices
    due = issue + timedelta(days=rng.choice([14, 30, 45, 60])) if rng.random() < 0.8 else None
    prefix = rng.choice(["INV-", "INV", "", "A", "SI-", "BILL-", "2024/"])
    number = f"{prefix}{rng.randint(1000, 99999):05d}" if prefix != "2024/" else f"{year}/{rng.randint(100, 9999):04d}"
    return InvoiceSpec(
        number=number, issue_date=issue, due_date=due, supplier=supplier, customer=customer,
        currency=currency, items=items, subtotal=subtotal, tax_rate=rate, tax=tax, total=total,
        tax_label=tax_label, date_order=date_order, number_style=number_style, symbol=symbol,
        template=template, injected=injected, show_qty=qty_column,
    )


def fmt_amount(v: Decimal, style: str) -> str:
    s = f"{v:,.2f}"
    if style == "eu":
        return s.replace(",", "X").replace(".", ",").replace("X", ".")
    if style == "in":
        whole, frac = f"{v:.2f}".split(".")
        neg = whole.startswith("-")
        whole = whole.lstrip("-")
        if len(whole) > 3:
            head, tail = whole[:-3], whole[-3:]
            groups = []
            while len(head) > 2:
                groups.insert(0, head[-2:])
                head = head[:-2]
            if head:
                groups.insert(0, head)
            whole = ",".join(groups + [tail])
        return ("-" if neg else "") + whole + "." + frac
    return s


def fmt_date(d: date, order: str, style: int = 0) -> str:
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    full = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
    if style == 1:
        return f"{full[d.month - 1]} {d.day}, {d.year}"
    if style == 2:
        return f"{d.day:02d}-{months[d.month - 1]}-{d.year}"
    if style == 3:
        return d.isoformat()
    if order == "mdy":
        return f"{d.month:02d}/{d.day:02d}/{d.year}"
    if order == "ymd":
        return d.isoformat()
    sep = "." if order == "dmy" and style == 4 else "/"
    return f"{d.day:02d}{sep}{d.month:02d}{sep}{d.year}"


def spec_to_dict(spec: InvoiceSpec) -> dict:
    return asdict(spec)
