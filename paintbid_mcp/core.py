"""Painting estimate math: a Python port of the PaintBid app's calculator (lib/feature/calc.dart, Dart → Python).

    gallons = area × coats ÷ coverage (ft² per gallon per coat) × (1 + waste)
    hours   = Σ surface area × coats ÷ production rate (per coat) + doors and windows per coat + prep per area
    bid     = (paint + sundries + labor hours × cost per hour + extras) ÷ (1 − (overhead + profit)), margin capped at 90 %

All math runs in US units (ft, ft², US gallons, hours) as in the app; the server converts metric in and out.
Defaults and their sources: the app's docs/SOURCES.md. Pure functions, no I/O.
"""
import math
from dataclasses import dataclass, field

EPS = 1e-9
MIN_CONTAINER_GAL = 0.05  # no paint is sold in less (a smaller size is a typo)
MAX_TRIES = 2000  # pail counts tried at most in one buy plan
MAX_MARGIN = 0.9  # overhead + profit as a share of the bid is capped here

FT = 0.3048  # ft → m
FT2 = 0.09290304  # ft² → m²
GAL = 3.785411784  # US gal → L
COVERAGE = FT2 / GAL  # ft²/gal → m²/L
LITRES_10 = 10 / GAL
LITRES_2_5 = 2.5 / GAL

USES = ("walls", "ceiling", "trim", "primer", "exterior")


def dart_round(x: float) -> int:
    """Dart's double.round(): half away from zero (Python's round() is half to even)."""
    return int(math.floor(x + 0.5)) if x >= 0 else -int(math.floor(-x + 0.5))


@dataclass(frozen=True)
class Paint:
    id: str
    name: str
    use: str
    coverage: float  # ft² per gallon per coat
    big_gal: float = 5
    big_price: float = 0
    small_gal: float = 1
    small_price: float = 0


def _preset(pid: str, name: str, use: str, coverage: float, pail: float, can: float, metric: bool) -> Paint:
    """Metric shops sell 10 L and 2.5 L: priced a bit more than half a 5-gal pail and below a gallon can."""
    return Paint(pid, name, use, coverage,
                 big_gal=LITRES_10 if metric else 5, big_price=float(dart_round(pail * 0.55)) if metric else pail,
                 small_gal=LITRES_2_5 if metric else 1, small_price=float(dart_round(can * 0.7)) if metric else can)


def presets(metric: bool) -> dict[str, Paint]:
    """Presets.paints + the exterior extra: coverage is the low end of published one-coat ranges, prices are
    typical US contractor prices that stand in until the painter types their supplier's."""
    return {p.id: p for p in (
        _preset("walls", "Wall paint", "walls", 350, 210, 48, metric),
        _preset("ceiling", "Ceiling flat", "ceiling", 350, 160, 38, metric),
        _preset("trim", "Trim & door enamel", "trim", 350, 280, 62, metric),
        _preset("primer", "Primer", "primer", 300, 140, 32, metric),
        _preset("exterior", "Exterior acrylic", "exterior", 250, 300, 66, metric),
    )}


def gallons(sqft_coats: float, coverage: float, waste: float = 0) -> float:
    if sqft_coats <= 0 or coverage <= 0:
        return 0.0
    return sqft_coats / coverage * (1 + max(0.0, waste))


@dataclass(frozen=True)
class BuyPlan:
    big: int
    small: int
    cost: float
    gallons: float

    def better_than(self, o: "BuyPlan") -> bool:
        if abs(self.cost - o.cost) > 0.005:
            return self.cost < o.cost
        if abs(self.gallons - o.gallons) > 1e-6:
            return self.gallons < o.gallons
        return self.big + self.small < o.big + o.small


def buy(need: float, p: Paint) -> BuyPlan:
    """The cheapest mix of pails and cans that holds [need] gallons; on equal cost (no prices) the least left over,
    then fewer containers. Only a window of pail counts is tried, never more than MAX_TRIES."""
    if need <= EPS:
        return BuyPlan(0, 0, 0.0, 0.0)
    has_big, has_small = p.big_gal > 0, p.small_gal > 0
    if not has_big and not has_small:
        return BuyPlan(0, 0, 0.0, 0.0)
    big_gal = max(p.big_gal, MIN_CONTAINER_GAL) if has_big else p.big_gal
    small_gal = max(p.small_gal, MIN_CONTAINER_GAL) if has_small else p.small_gal

    def fit(n: float, size: float) -> int:
        return 0 if n <= EPS else math.ceil(n / size - EPS)

    if not has_small:
        b = fit(need, big_gal)
        return BuyPlan(b, 0, b * p.big_price, b * big_gal)
    if not has_big:
        s = fit(need, small_gal)
        return BuyPlan(0, s, s * p.small_price, s * small_gal)
    top = fit(need, big_gal)
    slope = p.big_price - big_gal / small_gal * p.small_price
    lo, hi = 0, top
    if slope < -EPS:
        lo = max(0, top - math.ceil(p.small_price / -slope) - 1)
    if slope > EPS:
        hi = min(top, math.ceil(p.small_price / slope) + 1)
    if hi - lo > MAX_TRIES:
        if slope > EPS:
            hi = lo + MAX_TRIES
        else:
            lo = hi - MAX_TRIES
    best = None
    for b in range(lo, hi + 1):
        s = fit(need - b * big_gal, small_gal)
        plan = BuyPlan(b, s, b * p.big_price + s * p.small_price, b * big_gal + s * small_gal)
        if best is None or plan.better_than(best):
            best = plan
    return best


def bid_price(direct_cost: float, overhead: float, profit: float) -> float:
    """Cost-plus bid with margins (not markup): direct cost ÷ (1 − (overhead + profit)), capped at 90 %."""
    margin = min(max(overhead + profit, 0.0), MAX_MARGIN)
    return direct_cost / (1 - margin)


def round_up(price: float, step: int) -> float:
    """[price] rounded up to a whole multiple of [step]; the cents of an exact $4,400.30 don't push it to $4,450."""
    if step <= 0 or price <= 0:
        return price
    return float(math.ceil(dart_round(price) / step) * step)


def round_to_total(parts: list[float], total: int) -> list[int]:
    """Whole-number parts that add up to exactly [total] (largest remainder)."""
    s = sum(parts)
    if not parts or s <= 0:
        return [0 for _ in parts]
    scaled = [v / s * total for v in parts]
    out = [math.floor(v) for v in scaled]
    left = total - sum(out)
    order = sorted(range(len(parts)), key=lambda i: -(scaled[i] - out[i]))
    k = 0
    while left > 0:  # left < len(parts): bounded by the number of areas
        out[order[k]] += 1
        k = (k + 1) % len(order)
        left -= 1
    return out


@dataclass
class Area:
    """A room, a single wall, the outside of a house (perimeter × stories) or a set of cabinets. US units."""
    name: str = "Room"
    kind: str = "room"  # room | wall | exterior | cabinets
    length: float = 12  # room length, a wall's width, or the house's perimeter
    width: float = 12
    height: float = 8  # wall height; for the outside, the height of one story
    stories: int = 1
    soffit_depth: float = 1.5
    fascia: bool = False
    cabinet_doors: int = 0
    cabinet_drawers: int = 0
    qty: int = 1
    walls: bool = True
    wall_coats: int = 2
    prime_walls: bool = False
    ceiling: bool = True
    ceiling_coats: int = 1
    prime_ceiling: bool = False
    baseboard: bool = True
    crown: bool = False
    trim_coats: int = 2
    doors: int = 1
    paint_doors: bool = False
    windows: int = 1
    paint_windows: bool = False
    other_openings: float = 0  # ft² of closets, arches, built-ins, tile
    optional: bool = False

    @property
    def is_room(self) -> bool:
        return self.kind == "room"

    @property
    def is_exterior(self) -> bool:
        return self.kind == "exterior"

    @property
    def perimeter(self) -> float:
        return 2 * (self.length + self.width) if self.is_room else self.length

    @property
    def wall_height(self) -> float:
        return self.height * max(0, self.stories) if self.is_exterior else self.height

    @property
    def floor_sqft(self) -> float:
        return max(0.0, self.length * self.width) if self.is_room else 0.0


@dataclass
class AreaResult:
    area: Area
    wall_sqft: float
    ceiling_sqft: float
    running_trim_lf: float
    casing_lf: float
    door_slab_sqft: float
    primer_sqft: float
    gallons: dict  # paint id → gallons
    surfaces: list  # (surface, paint id, gallons)
    hours: float
    prep_hours: float = 0
    fixed_price: float = 0

    @property
    def trim_lf(self) -> float:
        return self.running_trim_lf + self.casing_lf

    @property
    def total_gallons(self) -> float:
        return sum(self.gallons.values())


@dataclass
class Job:
    areas: list = field(default_factory=list)
    paints: dict = field(default_factory=lambda: presets(False))
    waste: float = 0.10
    door_sqft: float = 21
    door_width: float = 3
    door_casing_lf: float = 17
    window_sqft: float = 12
    window_casing_lf: float = 14
    trim_sqft_per_lf: float = 0.5
    labor_rate: float = 32  # what a painter-hour costs the contractor, not the price charged
    wall_rate: float = 170  # ft²/h per coat
    ceiling_rate: float = 120  # ft²/h per coat
    trim_rate: float = 50  # lf/h per coat
    door_hours: float = 0.75  # per door side with its frame, per coat
    window_hours: float = 0.25  # per window trim, per coat
    prep_hours: float = 1  # per area
    exterior_rate: float = 75  # ft²/h per coat on outside walls
    crew: int = 2
    cabinet_door_price: float = 100
    cabinet_drawer_price: float = 50
    sundries: float = 0.15  # share of paint cost
    extras: float = 0  # trip, equipment, disposal
    overhead: float = 0.15
    profit: float = 0.20
    round_bid_to: int = 0

    def paint(self, use: str) -> Paint:
        return self.paints[use]

    def measure(self, a: Area) -> AreaResult:
        n = max(0, a.qty)
        if a.kind == "cabinets":
            pieces = max(0, a.cabinet_doors) * self.cabinet_door_price + \
                max(0, a.cabinet_drawers) * self.cabinet_drawer_price
            return AreaResult(a, 0, 0, 0, 0, 0, 0, {}, [], 0, 0, max(0.0, pieces) * n)
        doors, windows = max(0, a.doors), max(0, a.windows)
        openings = doors * self.door_sqft + windows * self.window_sqft + max(0.0, a.other_openings)
        wall = max(0.0, a.perimeter * a.wall_height - openings) if a.walls else 0.0
        if not a.ceiling:
            ceiling = 0.0
        elif a.is_exterior:
            ceiling = max(0.0, a.perimeter * a.soffit_depth)  # soffits under the eaves
        else:
            ceiling = a.floor_sqft
        run = max(0.0, a.perimeter - doors * self.door_width)
        running = ((run if a.baseboard and not a.is_exterior else 0.0)
                   + (a.perimeter if a.crown and not a.is_exterior else 0.0)
                   + (a.perimeter if a.fascia and a.is_exterior else 0.0))
        casing = (doors * self.door_casing_lf if a.paint_doors else 0.0) + \
            (windows * self.window_casing_lf if a.paint_windows else 0.0)
        slabs = doors * self.door_sqft if a.paint_doors else 0.0
        primer = (wall if a.prime_walls else 0.0) + (ceiling if a.prime_ceiling else 0.0)

        gal: dict[str, float] = {}
        surfaces = []

        def add(surface: str, p: Paint, sqft_coats: float):
            g = gallons(sqft_coats * n, p.coverage, self.waste)
            if g <= 0:
                return
            gal[p.id] = gal.get(p.id, 0.0) + g
            surfaces.append((surface, p.id, g))

        wall_p = self.paint("exterior" if a.is_exterior else "walls")
        ceiling_p = self.paint("exterior" if a.is_exterior else "ceiling")
        trim_p = wall_p if a.is_exterior else self.paint("trim")  # outside, trim takes the siding's product
        add("walls", wall_p, wall * a.wall_coats)
        add("ceiling", ceiling_p, ceiling * a.ceiling_coats)
        add("trim", trim_p, ((running + casing) * self.trim_sqft_per_lf + slabs) * a.trim_coats)
        add("primer", self.paint("primer"), primer)

        def per(amount: float, rate: float) -> float:
            return 0.0 if rate <= 0 else amount / rate

        hours = (per(wall * a.wall_coats + (wall if a.prime_walls else 0), self.exterior_rate if a.is_exterior
                     else self.wall_rate)
                 + per(ceiling * a.ceiling_coats + (ceiling if a.prime_ceiling else 0), self.ceiling_rate)
                 + per(running * a.trim_coats, self.trim_rate)
                 + (doors * self.door_hours * a.trim_coats if a.paint_doors else 0)
                 + (windows * self.window_hours * a.trim_coats if a.paint_windows else 0))
        prep = max(0.0, self.prep_hours) if wall + ceiling + running + casing > 0 else 0.0
        return AreaResult(a, wall * n, ceiling * n, running * n, casing * n, slabs * n, primer * n, gal, surfaces,
                          (hours + prep) * n, prep * n)


@dataclass
class PaintLine:
    paint: Paint
    gallons: float
    plan: BuyPlan


class Estimate:
    """A whole estimate: areas, products, crew speed and margins → material list, hours and bid."""

    def __init__(self, job: Job):
        self.job = job
        self.areas = [job.measure(a) for a in job.areas]
        totals: dict[str, float] = {}
        for r in self.included:
            for k, v in r.gallons.items():
                totals[k] = totals.get(k, 0.0) + v
        self.paints = [PaintLine(p, totals[p.id], buy(totals[p.id], p))
                       for p in job.paints.values() if totals.get(p.id, 0) > 0]

    @property
    def included(self) -> list:
        return [r for r in self.areas if not r.area.optional]

    def _sum(self, f) -> float:
        return sum(f(r) for r in self.included)

    fixed_total = property(lambda self: self._sum(lambda r: r.fixed_price))
    wall_sqft = property(lambda self: self._sum(lambda r: r.wall_sqft))
    ceiling_sqft = property(lambda self: self._sum(lambda r: r.ceiling_sqft))
    trim_lf = property(lambda self: self._sum(lambda r: r.trim_lf))
    floor_sqft = property(lambda self: self._sum(lambda r: r.area.floor_sqft * max(0, r.area.qty)))
    hours = property(lambda self: self._sum(lambda r: r.hours))
    prep_hours = property(lambda self: self._sum(lambda r: r.prep_hours))

    @property
    def painted_sqft(self) -> float:
        return self.wall_sqft + self.ceiling_sqft

    @property
    def gallons(self) -> float:
        return sum(l.gallons for l in self.paints)

    @property
    def paint_cost(self) -> float:
        return sum(l.plan.cost for l in self.paints)

    @property
    def sundries_cost(self) -> float:
        return self.paint_cost * max(0.0, self.job.sundries)

    @property
    def material_cost(self) -> float:
        return self.paint_cost + self.sundries_cost

    @property
    def labor_cost(self) -> float:
        return self.hours * self.job.labor_rate

    @property
    def days(self) -> float:
        return 0.0 if self.job.crew <= 0 else self.hours / (self.job.crew * 8)

    @property
    def direct_cost(self) -> float:
        return self.material_cost + self.labor_cost + self.job.extras

    @property
    def exact_bid(self) -> float:
        return bid_price(self.direct_cost, self.job.overhead, self.job.profit) + self.fixed_total

    @property
    def bid(self) -> float:
        return round_up(self.exact_bid, self.job.round_bid_to)

    @property
    def margin_capped(self) -> bool:
        return self.job.overhead + self.job.profit > MAX_MARGIN

    @property
    def _margin_scale(self) -> float:
        return MAX_MARGIN / (self.job.overhead + self.job.profit) if self.margin_capped else 1.0

    @property
    def overhead_amount(self) -> float:
        return (self.exact_bid - self.fixed_total) * self.job.overhead * self._margin_scale

    @property
    def profit_amount(self) -> float:
        """The profit share, plus whatever rounding the price up added."""
        return (self.exact_bid - self.fixed_total) * self.job.profit * self._margin_scale + self.bid - self.exact_bid

    @property
    def earned_per_hour(self) -> float:
        if self.hours <= 0:
            return 0.0
        return max(0.0, self.bid - self.fixed_total - self.material_cost - self.job.extras) / self.hours

    @property
    def price_per_sqft(self) -> float:
        """Interior painters quote per ft² of floor; exterior-only jobs fall back to painted area."""
        base = self.floor_sqft if self.floor_sqft > 0 else self.painted_sqft
        return 0.0 if base <= 0 else max(0.0, self.bid - self.fixed_total) / base

    def bid_with(self, area: Area) -> float:
        """The bid with an optional area accepted: its own difference, rounded up on its own."""
        accepted = [Area(**{**vars(a), "optional": False}) if a is area else a for a in self.job.areas]
        other = Estimate(Job(**{**vars(self.job), "areas": accepted}))
        return self.bid + round_up(other.exact_bid - self.exact_bid, self.job.round_bid_to)

    @property
    def bid_with_options(self) -> float:
        """The bid with every optional area accepted at once (pails they share counted once)."""
        accepted = [Area(**{**vars(a), "optional": False}) for a in self.job.areas]
        other = Estimate(Job(**{**vars(self.job), "areas": accepted}))
        return self.bid + round_up(other.exact_bid - self.exact_bid, self.job.round_bid_to)

    @property
    def area_prices(self) -> list[float]:
        """Per area: an included area's share of the bid (its labor plus its share of every product's cost, sundries
        on top, or the cabinets' price), or for an optional one what it adds to the bid."""
        lines = {l.paint.id: l for l in self.paints}
        sundries = 1 + max(0.0, self.job.sundries)
        weights = [r.hours * self.job.labor_rate
                   + sum(lines[k].plan.cost * v / lines[k].gallons for k, v in r.gallons.items() if k in lines)
                   * sundries for r in self.included]
        total = sum(weights)
        shared = self.bid - self.fixed_total
        out, k = [], 0
        for r in self.areas:
            if r.area.optional:
                out.append(max(0.0, self.bid_with(r.area) - self.bid))
            else:
                w = weights[k]
                k += 1
                out.append(r.fixed_price + (0.0 if total <= 0 else shared * w / total))
        return out

    @property
    def quoted_prices(self) -> list[int]:
        """Whole-money room prices as the quote prints them: included rooms split the rounded bid exactly."""
        all_ = self.area_prices
        idx = [i for i, r in enumerate(self.areas) if not r.area.optional]
        split = round_to_total([all_[i] for i in idx], dart_round(self.bid))
        prices = [dart_round(p) for p in all_]
        for k, i in enumerate(idx):
            prices[i] = split[k]
        return prices
