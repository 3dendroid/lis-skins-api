from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class Watch:
    id: int | None
    name: str
    max_price: float
    max_float: float | None = None
    min_discount: float = 0.10


@dataclass(frozen=True)
class Listing:
    id: int
    name: str
    price: float
    float_value: float | None
    unlock_at: str | None


@dataclass(frozen=True)
class Quote:
    """Lowest price of a skin on LIS-SKINS and the number of listings."""
    price: float
    count: int


@dataclass(frozen=True)
class Deal:
    """A skin that is now cheaper on LIS-SKINS than people usually pay for it."""
    name: str
    price: float
    market: float
    discount: float


@dataclass(frozen=True)
class Drop:
    """A watched skin that costs less than a week ago."""
    name: str
    price: float
    before: float

    @property
    def share(self) -> float:
        return 1 - self.price / self.before


@dataclass(frozen=True)
class Item:
    """Equal items of a Steam inventory."""
    name: str
    count: int
    icon: str


@dataclass(frozen=True)
class Owned:
    item: Item
    lis: float | None  # lowest price on LIS-SKINS
    sold: float | None  # usual sale on Skinport

    @property
    def value(self) -> float | None:
        """Of all these items; a sale tells more than an asking price."""
        price = self.sold or self.lis
        return price * self.item.count if price else None


@dataclass(frozen=True)
class Sale:
    """Steam sales of one day."""
    day: date
    price: float
    count: int


@dataclass(frozen=True)
class Reference:
    price: float
    preliminary: bool


@dataclass(frozen=True)
class Offer:
    watch: Watch
    listing: Listing
    reference: Reference | None
    discount: float | None
