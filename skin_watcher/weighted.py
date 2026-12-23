def weighted_median(values: list[tuple[float, int]]) -> float:
    """Median price where each (price, count) counts `count` times."""
    half = sum(count for _, count in values) / 2
    seen = 0
    for price, count in sorted(values):
        seen += count
        if seen >= half:
            return price
    raise ValueError("no values")
