"""Reputation levels based on active points balance.

Ranks are judged on ``points_balance`` — the spendable balance — so members
are ranked by what they currently have, not lifetime accumulation.
"""

from dataclasses import dataclass

from app.models.user import User


@dataclass(frozen=True)
class Level:
    name: str
    min_points: int
    color: str  # Tailwind-safe hex, used inline in templates


# Ordered ascending by threshold. A member always gets the highest level they qualify for.
_LEVELS = [
    Level("Newcomer", 0, "#9ca3af"),
    Level("Contributor", 250, "#22d3ee"),
    Level("Expert", 1_000, "#60a5fa"),
    Level("Master", 5_000, "#a78bfa"),
    Level("Legend", 20_000, "#f472b6"),
    Level("Mythic", 100_000, "#f59e0b"),
]


def level_for(points: int) -> Level:
    result = _LEVELS[0]
    for level in _LEVELS:
        if points >= level.min_points:
            result = level
    return result


def level_for_user(user: User) -> Level:
    return level_for(int(user.points_balance))


def next_level(points: int) -> Level | None:
    """The next rank above the current one, or None when already Mythic."""
    current = level_for(points)
    for level in _LEVELS:
        if level.min_points > current.min_points:
            return level
    return None


def level_progress(user: User) -> dict:
    """Percentage toward the next rank, for progress bars."""
    balance = int(user.points_balance)
    current = level_for(balance)
    nxt = next_level(balance)
    if nxt is None:
        return {"pct": 100, "level": current, "next": None, "remaining": 0}
    span = nxt.min_points - current.min_points
    done = balance - current.min_points
    pct = max(0, min(100, round(done * 100 / span))) if span > 0 else 100
    return {"pct": pct, "level": current, "next": nxt, "remaining": max(0, nxt.min_points - balance)}


def all_levels() -> list[Level]:
    return list(_LEVELS)
