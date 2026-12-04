"""PaintBid MCP: painting estimate math as a read-only MCP server (Python MCP SDK 2.x).

    pip install -r requirements.txt && python server.py      # http://127.0.0.1:8000/mcp
    python server.py --stdio                                 # for Claude Desktop, Cursor and other local clients
The Dre Dev MCP host imports this package next to the other apps' servers and mounts build_app() at /paintbid.

Pure arithmetic on the user's numbers: nothing is stored, nothing is logged with the inputs, nothing is sent anywhere.
"""
import os
import sys
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from . import core as c
from .links import AppLinks, WEBSITE_URL, app_links

MAX_SIZE = 10_000  # ft or m: far above any house, low enough that no call can strain the server
MAX_AREAS = 50
MAX_MONEY = 1e9
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


def _ro(title: str) -> ToolAnnotations:
    """READ_ONLY with the tool's title: directories (Claude's) read annotations.title."""
    return READ_ONLY.model_copy(update={"title": title})
CAVEAT = ("An estimate from the inputs and typical defaults: check coverage on the product's data sheet, time your own "
          "crew, and use your supplier's prices before quoting.")

server = MCPServer(
    name="paintbid",
    title="PaintBid: Painting Job Estimator",
    version="0.1.0",
    website_url=WEBSITE_URL,
    instructions=(
        "Painting contractor math from the PaintBid app: wall, ceiling and trim area of rooms, single walls and house "
        "exteriors less doors and windows, gallons or litres of paint per product with coats, coverage and waste, the "
        "cheapest mix of 5-gallon pails and gallon cans (or 10 L and 2.5 L), labor hours from per-coat production "
        "rates, and a cost-plus bid with overhead and profit as margins. Ask the user for room sizes and wall height "
        "when they are missing, and for their labor cost and paint prices before giving a price: the defaults are "
        "typical US figures, not theirs. Present results as estimates to check against the product data sheet and "
        "the crew's real pace."
    ),
)

System = Literal["imperial", "metric"]


class Conv:
    """US units inside, the user's units outside (the app's Units class)."""

    def __init__(self, system: str):
        self.metric = system == "metric"

    def length_in(self, v: float) -> float:
        return v / c.FT if self.metric else v

    def area_in(self, v: float) -> float:
        return v / c.FT2 if self.metric else v

    def coverage_in(self, v: float) -> float:
        return v / c.COVERAGE if self.metric else v

    def volume_in(self, v: float) -> float:
        return v / c.GAL if self.metric else v

    def area(self, v: float) -> float:
        return round(v * c.FT2, 2) if self.metric else round(v, 1)

    def length(self, v: float) -> float:
        return round(v * c.FT, 2) if self.metric else round(v, 1)

    def volume(self, v: float) -> float:
        return round(v * c.GAL, 2) if self.metric else round(v, 2)

    def coverage(self, v: float) -> float:
        return round(v * c.COVERAGE, 2) if self.metric else round(v, 1)

    @property
    def units(self) -> dict[str, str]:
        return ({"length": "m", "area": "m²", "volume": "L", "coverage": "m²/L"} if self.metric else
                {"length": "ft", "area": "ft²", "volume": "US gal", "coverage": "ft²/gal"})


class AreaIn(BaseModel):
    kind: Literal["room", "wall", "exterior", "cabinets"] = Field(
        "room", description="room = 4 walls and a ceiling (length × width); wall = one wall, accent wall or elevation "
                            "(length = its width); exterior = the outside of a house (length = its perimeter, height "
                            "= one story); cabinets = priced per door and drawer front")
    name: str = Field("", max_length=60, description="E.g. 'Bedroom', 'Kitchen'")
    length: float | None = Field(None, gt=0, le=MAX_SIZE, allow_inf_nan=False,
                                 description="Room length, the wall's width, or the house's perimeter (ft or m)")
    width: float | None = Field(None, gt=0, le=MAX_SIZE, allow_inf_nan=False, description="Room width (rooms only)")
    height: float | None = Field(None, gt=0, le=200, allow_inf_nan=False,
                                 description="Wall height; for an exterior, one story. Default 8 ft / 2.5 m, "
                                             "exterior 9 ft / 2.7 m")
    stories: int = Field(1, ge=0, le=10, description="Exterior only")
    qty: int = Field(1, ge=0, le=100, description="Identical rooms counted at once ('Bedroom × 3')")
    doors: int | None = Field(None, ge=0, le=200, description="Default 1 for a room or exterior, 0 for a wall")
    windows: int | None = Field(None, ge=0, le=200, description="Default 1")
    other_openings_area: float = Field(0, ge=0, le=1e6, allow_inf_nan=False,
                                       description="Area of other openings not painted (closets, arches, tile), "
                                                   "ft² or m²")
    walls: bool = True
    wall_coats: int = Field(2, ge=0, le=10)
    prime_walls: bool = Field(False, description="One coat of primer on the walls")
    ceiling: bool | None = Field(None, description="Paint the ceiling (exterior: the soffits). Default: rooms and "
                                                   "exteriors yes, single walls no")
    ceiling_coats: int = Field(1, ge=0, le=10)
    prime_ceiling: bool = False
    baseboard: bool | None = Field(None, description="Default yes for rooms, no otherwise")
    crown: bool = Field(False, description="Crown molding, the full perimeter")
    trim_coats: int = Field(2, ge=0, le=10)
    paint_doors: bool = Field(False, description="Door slabs and casing, one side each, in trim enamel")
    paint_windows: bool = Field(False, description="Window casing in trim enamel")
    soffit_depth: float | None = Field(None, ge=0, le=20, allow_inf_nan=False,
                                       description="Exterior: eave overhang, default 1.5 ft / 0.45 m")
    fascia: bool | None = Field(None, description="Exterior: fascia boards along the eaves, default yes")
    cabinet_doors: int = Field(0, ge=0, le=1000)
    cabinet_drawers: int = Field(0, ge=0, le=1000)
    optional: bool = Field(False, description="An add-on the client may accept: kept out of the total and priced "
                                              "by the difference it makes (estimate only)")


class ProductIn(BaseModel):
    use: Literal["walls", "ceiling", "trim", "primer", "exterior"]
    coverage: float | None = Field(None, gt=0, le=5000, allow_inf_nan=False,
                                   description="ft² per gallon per coat (or m² per litre) from the data sheet")
    pail_size: float | None = Field(None, ge=0, le=100, allow_inf_nan=False,
                                    description="Gallons or litres in the big container, 0 if not sold")
    pail_price: float | None = Field(None, ge=0, le=1e6, allow_inf_nan=False)
    can_size: float | None = Field(None, ge=0, le=100, allow_inf_nan=False,
                                   description="Gallons or litres in the small container, 0 if not sold")
    can_price: float | None = Field(None, ge=0, le=1e6, allow_inf_nan=False)


def _areas(areas: list[AreaIn], u: Conv, allow_cabinets: bool) -> tuple[list[c.Area], list[str]]:
    out, warnings = [], []
    for i, a in enumerate(areas):
        name = a.name or f"{a.kind.capitalize()} {i + 1}"
        if a.kind == "cabinets":
            if not allow_cabinets:
                raise ToolError("Cabinets are priced per door and drawer front, not by gallons: use "
                                "estimate_painting_job for them.")
            out.append(c.Area(name=name, kind="cabinets", cabinet_doors=a.cabinet_doors,
                              cabinet_drawers=a.cabinet_drawers, qty=a.qty, optional=a.optional))
            continue
        if a.length is None:
            raise ToolError(f"{name}: give its length (a room's length, a wall's width or the house's perimeter).")
        if a.kind == "room" and a.width is None:
            raise ToolError(f"{name}: a room needs its width too.")
        ext = a.kind == "exterior"
        height = u.length_in(a.height) if a.height is not None else (
            (2.7 / c.FT if u.metric else 9) if ext else (2.5 / c.FT if u.metric else 8))
        soffit = u.length_in(a.soffit_depth) if a.soffit_depth is not None else (0.45 / c.FT if u.metric else 1.5)
        area = c.Area(
            name=name, kind=a.kind, length=u.length_in(a.length),
            width=u.length_in(a.width) if a.width is not None else 0, height=height, stories=a.stories,
            soffit_depth=soffit, fascia=ext if a.fascia is None else a.fascia, qty=a.qty,
            walls=a.walls, wall_coats=a.wall_coats, prime_walls=a.prime_walls,
            ceiling=(a.kind != "wall") if a.ceiling is None else a.ceiling, ceiling_coats=a.ceiling_coats,
            prime_ceiling=a.prime_ceiling,
            baseboard=(a.kind == "room") if a.baseboard is None else a.baseboard, crown=a.crown,
            trim_coats=a.trim_coats,
            doors=(0 if a.kind == "wall" else 1) if a.doors is None else a.doors, paint_doors=a.paint_doors,
            windows=1 if a.windows is None else a.windows, paint_windows=a.paint_windows,
            other_openings=u.area_in(a.other_openings_area), optional=a.optional,
        )
        out.append(area)
    return out, warnings


def _paints(products: list[ProductIn] | None, u: Conv, keep_prices: bool) -> tuple[dict, set[str]]:
    """Presets for the unit system with the user's products laid over them; returns which uses got a price."""
    paints = c.presets(u.metric)
    priced: set[str] = set()
    seen: set[str] = set()
    for p in products or []:
        if p.use in seen:
            raise ToolError(f"Product '{p.use}' is listed twice.")
        seen.add(p.use)
        base = paints[p.use]
        paints[p.use] = c.Paint(
            base.id, base.name, base.use,
            coverage=u.coverage_in(p.coverage) if p.coverage is not None else base.coverage,
            big_gal=u.volume_in(p.pail_size) if p.pail_size is not None else base.big_gal,
            big_price=p.pail_price if p.pail_price is not None else base.big_price,
            small_gal=u.volume_in(p.can_size) if p.can_size is not None else base.small_gal,
            small_price=p.can_price if p.can_price is not None else base.small_price,
        )
        if p.pail_price is not None or p.can_price is not None:
            priced.add(p.use)
    if not keep_prices:  # gallons only: the containers with the least paint left over
        paints = {k: c.Paint(v.id, v.name, v.use, v.coverage, v.big_gal, 0, v.small_gal, 0) for k, v in paints.items()}
    return paints, priced


def _check_openings(areas: list[c.Area], job: c.Job, warnings: list[str]):
    for a in areas:
        if a.kind == "cabinets" or not a.walls:
            continue
        openings = max(0, a.doors) * job.door_sqft + max(0, a.windows) * job.window_sqft + a.other_openings
        if openings >= a.perimeter * a.wall_height:
            warnings.append(f"{a.name}: the doors, windows and other openings are as large as the walls, so no wall "
                            "area is left. Check the sizes.")


class SurfaceOut(BaseModel):
    surface: str = Field(description="walls, ceiling (soffits outside), trim or primer")
    product: str
    amount: float = Field(description="Paint in the volume unit, waste included")


class AreaOut(BaseModel):
    name: str
    kind: str
    qty: int
    wall_area: float
    ceiling_area: float = Field(description="Ceiling, or soffits for an exterior")
    trim_length: float = Field(description="Baseboard, crown, fascia and door/window casing")
    primer_area: float
    paint: list[SurfaceOut]
    hours: float | None = None
    price: float | None = Field(None, description="This area's share of the bid; for an optional one, what it adds")
    optional: bool = False


class ProductOut(BaseModel):
    product: str
    use: str
    coverage: float = Field(description="Per coat, in the coverage unit")
    amount_needed: float = Field(description="Volume unit, waste included")
    pails: int
    cans: int
    pail_size: float
    can_size: float
    amount_bought: float
    cost: float | None = None


class GallonsResult(BaseModel):
    units: dict[str, str]
    waste_percent: float
    areas: list[AreaOut]
    products: list[ProductOut]
    total_paint: float = Field(description="All products, volume unit")
    wall_area: float
    ceiling_area: float
    warnings: list[str]
    method: str
    more: AppLinks


def _product_out(lines: list[c.PaintLine], u: Conv, with_cost: bool) -> list[ProductOut]:
    return [ProductOut(product=l.paint.name, use=l.paint.use, coverage=u.coverage(l.paint.coverage),
                       amount_needed=u.volume(l.gallons), pails=l.plan.big, cans=l.plan.small,
                       pail_size=u.volume(l.paint.big_gal), can_size=u.volume(l.paint.small_gal),
                       amount_bought=u.volume(l.plan.gallons),
                       cost=round(l.plan.cost, 2) if with_cost else None) for l in lines]


def _area_out(r: c.AreaResult, paints: dict, u: Conv, hours: bool, price: float | None = None) -> AreaOut:
    names = {p.id: p.name for p in paints.values()}
    return AreaOut(name=r.area.name, kind=r.area.kind, qty=r.area.qty, wall_area=u.area(r.wall_sqft),
                   ceiling_area=u.area(r.ceiling_sqft), trim_length=u.length(r.trim_lf),
                   primer_area=u.area(r.primer_sqft),
                   paint=[SurfaceOut(surface=s, product=names[pid], amount=u.volume(g)) for s, pid, g in r.surfaces],
                   hours=round(r.hours, 2) if hours else None,
                   price=round(price, 2) if price is not None else None, optional=r.area.optional)


METHOD_AREA = ("Walls = perimeter × height − doors (21 ft², 3 × 7 ft) − windows (12 ft², 3 × 4 ft) − other openings; "
               "ceiling = floor area; exterior walls = perimeter × story height × stories, soffits = perimeter × eave "
               "depth. Trim paint = (baseboard + crown/fascia + casing, 17 lf a door side and 14 lf a window) × "
               "0.5 ft² per linear foot + door slabs, per coat. Paint = area × coats ÷ coverage × (1 + waste). "
               "Default coverage per coat: walls, ceiling and trim 350 ft²/gal (8.6 m²/L), primer 300, exterior "
               "acrylic 250 (low end of published data-sheet ranges).")


@server.tool(title="Paint needed for rooms and walls (gallons or litres)", annotations=_ro("Paint needed for rooms and walls (gallons or litres)"))
def calculate_paint_gallons(
    areas: list[AreaIn] = Field(min_length=1, max_length=MAX_AREAS,
                                description="Rooms, single walls or house exteriors to paint"),
    unit_system: System = Field("imperial", description="imperial: ft, ft², US gallons; metric: m, m², litres"),
    waste_percent: float = Field(10, ge=0, le=100, allow_inf_nan=False,
                                 description="Extra paint for rollers, trays and touch-ups, PaintBid's default 10 %"),
    products: list[ProductIn] | None = Field(None, max_length=5,
                                             description="Coverage or container sizes that differ from the defaults"),
    door_area: float | None = Field(None, gt=0, le=1000, allow_inf_nan=False,
                                    description="Area taken off per door, default 21 ft² (1.95 m²)"),
    window_area: float | None = Field(None, gt=0, le=1000, allow_inf_nan=False,
                                      description="Area taken off per window, default 12 ft² (1.11 m²)"),
) -> GallonsResult:
    """How much paint to buy for rooms, accent walls or a house exterior: wall and ceiling square footage less doors
    and windows, trim, coats and primer, gallons (or litres) per product with waste, and how many 5-gallon pails and
    1-gallon cans (10 L and 2.5 L in metric) hold it with the least left over. Formula: paint = area × coats ÷
    coverage per coat × (1 + waste), the way PaintBid's paint calculator and estimates count it."""
    u = Conv(unit_system)
    paints, _ = _paints(products, u, keep_prices=False)
    job = c.Job(paints=paints, waste=waste_percent / 100, prep_hours=0)
    if door_area is not None:
        job.door_sqft = u.area_in(door_area)
    if window_area is not None:
        job.window_sqft = u.area_in(window_area)
    job.areas, warnings = _areas(areas, u, allow_cabinets=False)
    for a in job.areas:
        a.optional = False
    _check_openings(job.areas, job, warnings)
    e = c.Estimate(job)
    if e.gallons <= 0:
        warnings.append("Nothing to paint: every surface is switched off, has 0 coats or no area left.")
    return GallonsResult(
        units=u.units, waste_percent=waste_percent,
        areas=[_area_out(r, paints, u, hours=False) for r in e.areas],
        products=_product_out(e.paints, u, with_cost=False),
        total_paint=u.volume(e.gallons), wall_area=u.area(e.wall_sqft), ceiling_area=u.area(e.ceiling_sqft),
        warnings=warnings,
        method=METHOD_AREA + " Containers: the mix of pails and cans with the least paint left over, then the "
                             "fewest containers. " + CAVEAT,
        more=app_links("gallons"),
    )


class EstimateResult(BaseModel):
    units: dict[str, str]
    currency: str
    areas: list[AreaOut]
    products: list[ProductOut]
    total_paint: float
    wall_area: float
    ceiling_area: float
    floor_area: float
    labor_hours: float = Field(description="Painter-hours, prep included")
    prep_hours: float
    crew_days: float = Field(description="Working days for the crew at 8 hours a day")
    paint_cost: float
    sundries_cost: float
    labor_cost: float
    extras: float
    direct_cost: float
    overhead_amount: float
    profit_amount: float = Field(description="Profit, plus whatever rounding the bid up added")
    cabinets_price: float
    bid: float = Field(description="The price to quote, before any sales tax")
    bid_with_options: float = Field(description="The bid with every optional area accepted")
    price_per_floor_area: float = Field(description="Bid (cabinets aside) per ft² or m² of floor; painted area for "
                                                    "exterior-only jobs")
    earned_per_hour: float = Field(description="What the bid brings in per painter-hour after paint, sundries and "
                                               "extras")
    warnings: list[str]
    method: str
    more: AppLinks


@server.tool(title="Estimate a painting job (hours, materials, bid)", annotations=_ro("Estimate a painting job (hours, materials, bid)"))
def estimate_painting_job(
    areas: list[AreaIn] = Field(min_length=1, max_length=MAX_AREAS,
                                description="Rooms, walls, house exteriors and cabinets in the job"),
    unit_system: System = Field("imperial", description="imperial: ft, ft², US gallons; metric: m, m², litres"),
    currency: str = Field("$", max_length=8, description="Label only; no conversion"),
    labor_cost_per_hour: float = Field(32, ge=0, le=10_000, allow_inf_nan=False,
                                       description="What one painter-hour costs you (wage + payroll), not what you "
                                                   "charge; default $32 = BLS median painter wage × 1.35"),
    products: list[ProductIn] | None = Field(None, max_length=5,
                                             description="Your coverage, container sizes and prices per product"),
    wall_rate: float = Field(170, gt=0, le=10_000, allow_inf_nan=False,
                             description="Wall production rate per coat, ft²/h (m²/h); default 170 ft²/h"),
    ceiling_rate: float = Field(120, gt=0, le=10_000, allow_inf_nan=False,
                                description="Ceiling and soffit rate per coat, ft²/h (m²/h); default 120"),
    trim_rate: float = Field(50, gt=0, le=10_000, allow_inf_nan=False,
                             description="Baseboard, crown and fascia rate per coat, ft/h (m/h); default 50"),
    exterior_rate: float = Field(75, gt=0, le=10_000, allow_inf_nan=False,
                                 description="Exterior wall rate per coat, ft²/h (m²/h); default 75"),
    door_hours: float = Field(0.75, ge=0, le=100, allow_inf_nan=False,
                              description="Hours per door side with its frame, per coat"),
    window_hours: float = Field(0.25, ge=0, le=100, allow_inf_nan=False, description="Hours per window, per coat"),
    prep_hours_per_area: float = Field(1, ge=0, le=1000, allow_inf_nan=False,
                                       description="Moving furniture, masking, patching, clean-up, per room"),
    crew: int = Field(2, ge=1, le=100, description="Painters on the job, for the days"),
    waste_percent: float = Field(10, ge=0, le=100, allow_inf_nan=False),
    sundries_percent: float = Field(15, ge=0, le=500, allow_inf_nan=False,
                                    description="Tape, plastic, rollers, caulk, as % of paint cost"),
    extras: float = Field(0, ge=0, le=MAX_MONEY, allow_inf_nan=False, description="Trip, equipment, disposal"),
    overhead_percent: float = Field(15, ge=0, le=100, allow_inf_nan=False, description="Share of the price (margin)"),
    profit_percent: float = Field(20, ge=0, le=100, allow_inf_nan=False, description="Share of the price (margin)"),
    round_bid_up_to: int = Field(0, ge=0, le=100_000, description="Round the bid up to a multiple of this, 0 = exact"),
    cabinet_door_price: float = Field(100, ge=0, le=1e5, allow_inf_nan=False,
                                      description="Price charged per cabinet door, paint and labor included"),
    cabinet_drawer_price: float = Field(50, ge=0, le=1e5, allow_inf_nan=False),
) -> EstimateResult:
    """Price a painting job room by room the way PaintBid does: paint per product with pails and cans to buy, labor
    hours from per-coat production rates (walls 170 ft²/h, ceilings 120 ft²/h, trim 50 lf/h, door 0.75 h a side, from
    PaintScout's published two-coat rates), prep per room, sundries, then a cost-plus bid with overhead and profit
    as margins: bid = direct cost ÷ (1 − (overhead + profit)), margin capped at 90 %. Also gives crew days, each
    room's price, price per square foot of floor and what the job earns per painter-hour."""
    u = Conv(unit_system)
    paints, priced = _paints(products, u, keep_prices=True)
    job = c.Job(
        paints=paints, waste=waste_percent / 100, labor_rate=labor_cost_per_hour,
        wall_rate=u.area_in(wall_rate), ceiling_rate=u.area_in(ceiling_rate), trim_rate=u.length_in(trim_rate),
        exterior_rate=u.area_in(exterior_rate), door_hours=door_hours, window_hours=window_hours,
        prep_hours=prep_hours_per_area, crew=crew, cabinet_door_price=cabinet_door_price,
        cabinet_drawer_price=cabinet_drawer_price, sundries=sundries_percent / 100, extras=extras,
        overhead=overhead_percent / 100, profit=profit_percent / 100, round_bid_to=round_bid_up_to,
    )
    job.areas, warnings = _areas(areas, u, allow_cabinets=True)
    _check_openings(job.areas, job, warnings)
    e = c.Estimate(job)
    used = {l.paint.use for l in e.paints}
    sample = sorted(used - priced)
    if sample:
        warnings.append("Paint prices for " + ", ".join(sample) + " are PaintBid's sample prices (typical US "
                        "contractor prices, e.g. $210 a 5-gal pail of wall paint): give your supplier's prices.")
    if labor_cost_per_hour == 32:
        warnings.append("Labor cost is the default $32 per painter-hour (BLS median painter wage plus about 35 % "
                        "payroll costs): use your own.")
    if e.margin_capped:
        warnings.append("Overhead + profit is over 90 % of the price: both were scaled down to 90 % together.")
    lines = e.area_prices
    money = lambda v: round(v, 2)  # noqa: E731
    return EstimateResult(
        units=u.units, currency=currency,
        areas=[_area_out(r, paints, u, hours=True, price=p) for r, p in zip(e.areas, lines)],
        products=_product_out(e.paints, u, with_cost=True),
        total_paint=u.volume(e.gallons), wall_area=u.area(e.wall_sqft), ceiling_area=u.area(e.ceiling_sqft),
        floor_area=u.area(e.floor_sqft), labor_hours=round(e.hours, 2), prep_hours=round(e.prep_hours, 2),
        crew_days=round(e.days, 2), paint_cost=money(e.paint_cost), sundries_cost=money(e.sundries_cost),
        labor_cost=money(e.labor_cost), extras=money(extras), direct_cost=money(e.direct_cost),
        overhead_amount=money(e.overhead_amount), profit_amount=money(e.profit_amount),
        cabinets_price=money(e.fixed_total), bid=money(e.bid), bid_with_options=money(e.bid_with_options),
        price_per_floor_area=money(e.price_per_sqft * (1 / c.FT2 if u.metric else 1)),
        earned_per_hour=money(e.earned_per_hour),
        warnings=warnings,
        method=METHOD_AREA + " Hours = Σ area × coats ÷ rate per coat (+ primer coat), doors and windows per coat, "
                             "plus prep per area. Containers: the cheapest mix of pails and cans. Direct cost = paint "
                             "+ sundries + hours × labor cost + extras; bid = direct cost ÷ (1 − (overhead + "
                             "profit)) + cabinets at their price per piece. " + CAVEAT,
        more=app_links("estimate"),
    )


class PurchasePlan(BaseModel):
    unit: str
    amount_needed: float
    pails: int
    cans: int
    pail_size: float
    can_size: float
    amount_bought: float
    left_over: float
    cost: float
    how: str
    more: AppLinks


@server.tool(title="Cheapest mix of paint pails and cans", annotations=_ro("Cheapest mix of paint pails and cans"))
def plan_paint_purchase(
    amount_needed: float = Field(gt=0, le=100_000, allow_inf_nan=False,
                                 description="Paint needed, gallons (imperial) or litres (metric)"),
    unit_system: System = "imperial",
    pail_size: float | None = Field(None, ge=0, le=100, allow_inf_nan=False,
                                    description="Big container, default 5 gal (10 L); 0 if not sold"),
    pail_price: float = Field(0, ge=0, le=1e6, allow_inf_nan=False),
    can_size: float | None = Field(None, ge=0, le=100, allow_inf_nan=False,
                                   description="Small container, default 1 gal (2.5 L); 0 if not sold"),
    can_price: float = Field(0, ge=0, le=1e6, allow_inf_nan=False),
) -> PurchasePlan:
    """Whether to buy a 5-gallon pail or gallon cans (or 10 L and 2.5 L in metric): the cheapest mix of the two
    container sizes that holds the paint needed. On equal cost (no prices given) it picks the least paint left over,
    then the fewest containers, the way PaintBid builds its paint order."""
    u = Conv(unit_system)
    big = u.volume_in(pail_size) if pail_size is not None else (c.LITRES_10 if u.metric else 5)
    small = u.volume_in(can_size) if can_size is not None else (c.LITRES_2_5 if u.metric else 1)
    if big <= 0 and small <= 0:
        raise ToolError("At least one container size must be above 0.")
    p = c.Paint("x", "x", "walls", 350, big_gal=big, big_price=pail_price, small_gal=small, small_price=can_price)
    need = u.volume_in(amount_needed)
    plan = c.buy(need, p)
    priced = pail_price > 0 or can_price > 0
    return PurchasePlan(
        unit=u.units["volume"], amount_needed=amount_needed, pails=plan.big, cans=plan.small,
        pail_size=u.volume(max(big, c.MIN_CONTAINER_GAL) if big > 0 else 0),
        can_size=u.volume(max(small, c.MIN_CONTAINER_GAL) if small > 0 else 0),
        amount_bought=u.volume(plan.gallons), left_over=u.volume(max(0.0, plan.gallons - need)),
        cost=round(plan.cost, 2),
        how=("The cheapest mix; on a tie, the least paint left over, then fewer containers." if priced else
             "No prices given: the mix with the least paint left over, then the fewest containers."),
        more=app_links("purchase"),
    )


class BidResult(BaseModel):
    material_cost: float
    labor_cost: float
    extras: float
    direct_cost: float
    bid: float
    exact_bid: float = Field(description="Before rounding up")
    overhead_amount: float
    profit_amount: float = Field(description="Profit, plus whatever rounding up added")
    markup_percent: float = Field(description="The same price as a markup on direct cost")
    earned_per_hour: float | None = Field(None, description="Bid less materials and extras, per labor hour")
    warnings: list[str]
    method: str
    more: AppLinks


@server.tool(title="Painting bid price from costs (margin, not markup)", annotations=_ro("Painting bid price from costs (margin, not markup)"))
def price_painting_bid(
    material_cost: float = Field(ge=0, le=MAX_MONEY, allow_inf_nan=False, description="Paint and sundries"),
    labor_hours: float = Field(0, ge=0, le=1e6, allow_inf_nan=False, description="Painter-hours"),
    labor_cost_per_hour: float = Field(32, ge=0, le=10_000, allow_inf_nan=False,
                                       description="What a painter-hour costs you, not what you charge"),
    extras: float = Field(0, ge=0, le=MAX_MONEY, allow_inf_nan=False, description="Trip, equipment, disposal"),
    overhead_percent: float = Field(15, ge=0, le=100, allow_inf_nan=False, description="Share of the price"),
    profit_percent: float = Field(20, ge=0, le=100, allow_inf_nan=False, description="Share of the price"),
    round_up_to: int = Field(0, ge=0, le=100_000, description="Round the bid up to a multiple of this, 0 = exact"),
) -> BidResult:
    """The price to quote for a painting job from its costs, with overhead and profit as margins on the price (not a
    markup on cost): bid = (materials + labor hours × labor cost + extras) ÷ (1 − (overhead + profit)). 15 % overhead
    and 20 % profit is a 53.8 % markup, not 35 %. Margins over 90 % are capped; rounding up goes to profit."""
    direct = material_cost + labor_hours * labor_cost_per_hour + extras
    if direct <= 0:
        raise ToolError("Give some cost: material_cost, labor_hours or extras.")
    oh, pr = overhead_percent / 100, profit_percent / 100
    exact = c.bid_price(direct, oh, pr)
    bid = c.round_up(exact, round_up_to)
    capped = oh + pr > c.MAX_MARGIN
    scale = c.MAX_MARGIN / (oh + pr) if capped else 1.0
    warnings = ["Overhead + profit is over 90 % of the price: both were scaled down to 90 % together."] if capped \
        else []
    return BidResult(
        material_cost=round(material_cost, 2), labor_cost=round(labor_hours * labor_cost_per_hour, 2),
        extras=round(extras, 2), direct_cost=round(direct, 2), bid=round(bid, 2), exact_bid=round(exact, 2),
        overhead_amount=round(exact * oh * scale, 2), profit_amount=round(exact * pr * scale + bid - exact, 2),
        markup_percent=round((exact / direct - 1) * 100, 2),
        earned_per_hour=round(max(0.0, bid - material_cost - extras) / labor_hours, 2) if labor_hours > 0 else None,
        warnings=warnings,
        method="Margin pricing as in PaintBid (Calc.bidPrice): direct cost ÷ (1 − margin), margin = overhead + profit "
               "capped at 90 %; rounding up to the step goes to profit.",
        more=app_links("bid"),
    )


# Plain-text routes next to /mcp: the OpenAI domain check and a health check for the proxy and uptime monitors.
from starlette.requests import Request
from starlette.responses import PlainTextResponse


@server.custom_route("/.well-known/openai-apps-challenge", methods=["GET"])
async def openai_apps_challenge(request: Request) -> PlainTextResponse:
    token = os.environ.get("OPENAI_APPS_CHALLENGE", "").strip()
    return PlainTextResponse(token, status_code=200 if token else 404)


@server.custom_route("/health", methods=["GET"])
async def health(request: Request) -> PlainTextResponse:
    return PlainTextResponse("ok")


def build_app():
    """PUBLIC_HOST (e.g. mcp.zhukovskyi.space) is the Host the proxy passes; other hosts are refused (DNS rebinding
    protection). Without it only localhost works."""
    from mcp.server.transport_security import TransportSecuritySettings

    port = os.environ.get("PORT", "8000")
    hosts = ["127.0.0.1", f"127.0.0.1:{port}", "localhost", f"localhost:{port}"]
    origins = ["https://chatgpt.com", "https://chat.openai.com", "https://platform.openai.com", "https://claude.ai"]
    origins += [o.strip() for o in os.environ.get("EXTRA_ALLOWED_ORIGINS", "").split(",") if o.strip()]
    public = os.environ.get("PUBLIC_HOST", "").strip()
    if public:
        hosts.append(public)
        origins.append(f"https://{public}")
    security = TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=origins)
    app = server.streamable_http_app(stateless_http=True, json_response=True, transport_security=security,
                                     host=os.environ.get("HOST", "127.0.0.1"),
                                     streamable_http_path=os.environ.get("MCP_PATH", "/mcp"))
    return NoStreamOnGet(app)  # .app is the inner Starlette app; the multi-server host starts its lifespan


class NoStreamOnGet:
    """Stateless JSON server: GET on the MCP path answers 405 at once instead of holding an event stream open."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "GET" and scope["path"].rstrip("/").endswith("/mcp"):
            await PlainTextResponse("MCP endpoint: send JSON-RPC with POST.", status_code=405,
                                    headers={"Allow": "POST"})(scope, receive, send)
            return
        await self.app(scope, receive, send)


def main():
    if "--stdio" in sys.argv:
        server.run("stdio")
    else:
        import uvicorn

        uvicorn.run(build_app(), host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "8000")),
                    proxy_headers=True, forwarded_allow_ips="127.0.0.1", access_log=True)
