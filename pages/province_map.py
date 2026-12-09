"""The overview's map (DATA_MODEL.md §35): Belgium's provinces shaded by how
many active member dojos each has, with a dot per active member dojo whose
address was found. Drawn on the server as SVG paths (`pages/partials/
_province_map.html`): no map tiles, no script, nothing from another site.

The provinces come from `geo.AdministrativeBoundary` (reference data),
simplified and projected once and cached for a day (`shapes()`); the counts
and dots are built with the overview's figures. Brussels has no province, so
it shows as the country's outline inside Vlaams-Brabant.
"""

import math
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from django.contrib.gis.geos import GEOSGeometry, MultiPolygon, Polygon
from django.db.models import Count

from core.caching import cached
from dojos.models import Dojo
from geo.models import AdministrativeBoundary

if TYPE_CHECKING:
    from django.db.models import QuerySet

SHAPES_KEY = "pages:province_map:shapes"
SHAPES_TIMEOUT = 24 * 60 * 60
WIDTH = 600  # the SVG's viewBox width; the height follows Belgium's shape
PADDING = 6
SIMPLIFY = 0.003  # degrees, about 200-300 m: invisible at this size, a tenth of the points
LEVELS = 4  # shades for one dojo or more; level 0 is a province without any


@dataclass
class Shape:
    id: int
    name: str
    d: str  # SVG path data


@dataclass
class Shapes:
    width: int = WIDTH
    height: int = 0
    country: str = ""  # path data of Belgium's outline (Brussels shows through it)
    provinces: list[Shape] = field(default_factory=list)
    # The projection, kept to place the dots: x = (lon - west) * kx + PADDING, y = (north - lat) * ky + PADDING.
    west: float = 0.0
    north: float = 0.0
    kx: float = 1.0
    ky: float = 1.0

    def point(self, lon: float, lat: float) -> tuple[float, float]:
        return (round((lon - self.west) * self.kx + PADDING, 1), round((self.north - lat) * self.ky + PADDING, 1))


@dataclass
class Province:
    name: str
    d: str
    count: int
    level: int  # 0 (no dojo) to LEVELS


@dataclass
class Dot:
    name: str
    x: float
    y: float


@dataclass
class LegendStep:
    level: int
    low: int
    high: int


@dataclass
class ProvinceMap:
    width: int = WIDTH
    height: int = 0
    country: str = ""
    provinces: list[Province] = field(default_factory=list)
    dots: list[Dot] = field(default_factory=list)
    legend: list[LegendStep] = field(default_factory=list)
    unmapped: int = 0  # active member dojos without a location, so without a dot


def _path(geometry: GEOSGeometry, shapes: Shapes) -> str:
    """SVG path data for a (multi)polygon: every ring a closed subpath."""
    if isinstance(geometry, MultiPolygon):
        polygons = [p for p in geometry if isinstance(p, Polygon)]
    elif isinstance(geometry, Polygon):
        polygons = [geometry]
    else:
        return ""
    parts = []
    for polygon in polygons:
        for ring in polygon:
            points = [shapes.point(lon, lat) for lon, lat in ring.coords]
            parts.append("M" + "L".join(f"{x:g},{y:g}" for x, y in points) + "Z")
    return "".join(parts)


def _build_shapes() -> Shapes:
    boundaries = list(AdministrativeBoundary.objects.all())
    country = next((b for b in boundaries if b.kind == AdministrativeBoundary.COUNTRY), None)
    provinces = [b for b in boundaries if b.kind == AdministrativeBoundary.PROVINCE]
    if not provinces:
        return Shapes()
    outline = country.boundary if country else provinces[0].boundary
    west, south, east, north = outline.extent
    for province in provinces:
        w, s, e, n = province.boundary.extent
        west, south, east, north = min(west, w), min(south, s), max(east, e), max(north, n)
    # Equirectangular: a degree of longitude is cos(latitude) of a degree of latitude, true enough for Belgium.
    kx = (WIDTH - 2 * PADDING) / (east - west)
    ky = kx / math.cos(math.radians((north + south) / 2))
    shapes = Shapes(west=west, north=north, kx=kx, ky=ky)
    shapes.height = math.ceil((north - south) * ky + 2 * PADDING)
    if country:
        shapes.country = _path(country.boundary.simplify(SIMPLIFY, preserve_topology=True), shapes)
    shapes.provinces = [
        Shape(p.pk, p.name, _path(p.boundary.simplify(SIMPLIFY, preserve_topology=True), shapes))
        for p in sorted(provinces, key=lambda p: p.name)
    ]
    return shapes


def shapes() -> Shapes:
    """The projected provinces, cached for a day (boundaries are reference data)."""
    return cached(SHAPES_KEY, _build_shapes, SHAPES_TIMEOUT, name="province_map")


def _step(highest: int) -> int:
    return max(1, math.ceil(highest / LEVELS))


def build(active: "QuerySet[Dojo]") -> ProvinceMap:
    """The map for these (active member) dojos."""
    base = shapes()
    counts = dict(
        active.filter(province__isnull=False)
        .values_list("province")
        .annotate(n=Count("pk"))
        .values_list("province", "n")
    )
    step = _step(max(counts.values(), default=0))
    provinces = []
    for shape in base.provinces:
        count = counts.get(shape.id, 0)
        provinces.append(Province(shape.name, shape.d, count, min(LEVELS, math.ceil(count / step))))
    dots = []
    for name, location in active.filter(location__isnull=False).order_by("name").values_list("name", "location"):
        if location is None:
            continue
        x, y = base.point(location.x, location.y)
        dots.append(Dot(name, x, y))
    legend = [LegendStep(0, 0, 0)] + [
        LegendStep(level, (level - 1) * step + 1, level * step) for level in range(1, LEVELS + 1)
    ]
    return ProvinceMap(
        width=base.width,
        height=base.height,
        country=base.country,
        provinces=provinces,
        dots=dots,
        legend=legend,
        unmapped=active.filter(location__isnull=True).count(),
    )
