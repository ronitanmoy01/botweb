from datetime import datetime

from fastapi import Request
from fastapi.templating import Jinja2Templates
from markupsafe import escape

from app.core.config import BASE_DIR, get_settings
from app.models.user import ADMIN_ROLES

def _page_context(request: Request) -> dict:
    from app.dependencies.auth import get_csrf_token
    from app.services.messaging import REACTION_EMOJIS
    # Set by the global get_current_user dependency in app.main, so every page sees the signed-in user.
    return {
        "current_user": getattr(request.state, "current_user", None),
        "reaction_emojis": REACTION_EMOJIS,
        "admin_roles": ADMIN_ROLES,
        "csrf_token": get_csrf_token(request),
        "unread_messages": getattr(request.state, "unread_messages", 0),
        "unread_notifications": getattr(request.state, "unread_notifications", 0),
        "pending_friend_requests": getattr(request.state, "pending_friend_requests", 0),
    }


def _truncate(text: str, limit: int) -> str:
    """Cut to a word boundary and add an ellipsis, so meta descriptions stay unique and readable."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",.:;") + "..."


def _meta_description(page_title: str = "", movie=None, series=None, heading: str = "") -> str:
    """Build a unique meta description per page so no two URLs share the same snippet.

    Uses the page's own content (title, short_description, listing heading) and falls
    back to a generic line for utility pages. Keeps descriptions 50-155 characters.
    """
    site = get_settings().site_name
    title = page_title or ""
    item = movie or series
    if item is not None and not hasattr(item, "short_description"):
        item = None  # a list (e.g. search results) is not a single title

    if item:
        bits = []
        if item.short_description:
            bits.append(item.short_description)
        elif item.description:
            bits.append(item.description)
        if item.release_year:
            bits.append(f"Released {item.release_year}.")
        if item.rating:
            bits.append(f"Rated {item.rating:.1f} on IMDb.")
        desc = " ".join(bits)
        return _truncate(desc or f"{title} — watch, reviews and cast on {site}.", 155)

    heading = heading or title
    # Utility pages without a listing heading get a page-specific line.
    if title == "Search":
        return f"Search movies and series on {site} by title, genre, language or country."
    if title == "Home":
        return f"Watch movies and TV series on {site} — latest releases, exclusive content, reviews and ratings."
    if title == "My Favorites":
        return f"Your saved favorites on {site} — the movies and series you marked to rewatch."
    if title == "My Watchlist":
        return f"Your watchlist on {site} — titles queued up to watch later."
    if heading:
        return _truncate(f"{heading} — browse the latest titles and series on {site}.", 155)
    return f"{title} on {site} — movies and series, reviews, ratings and cast."


def _poster_url(path: str | None) -> str:
    """Return the full poster URL (external or local).

    Handles both direct IMDb URLs (https://...) and legacy local uploads
    (uploads/...). Local paths get a leading slash; external URLs pass through.
    """
    if not path:
        return ""
    if path.startswith(("http://", "https://")):
        return path
    return f"/{path}" if not path.startswith("/") else path


def _person_links(names: str) -> str:
    """Convert comma-separated names to clickable links.

    Input: "Bong Joon Ho, Han Jin-won"
    Output: '<a href="/person/bong-joon-ho/">Bong Joon Ho</a>, <a href="/person/han-jin-won/">Han Jin-won</a>'

    Escapes HTML in names to prevent stored XSS from DB-sourced director/writer/actor fields.
    """
    from app.services.media import slugify
    from urllib.parse import quote
    if not names or not names.strip():
        return ""
    parts = [n.strip() for n in names.split(",") if n.strip()]
    # The href is percent-encoded, not HTML-escaped: a '"' in a slug decodes back to
    # a real quote before attribute parsing, so escaping alone cannot keep it inert.
    links = [f'<a href="/person/{quote(slugify(n), safe="")}/" class="text-accent hover:underline">{escape(n)}</a>' for n in parts]
    return ", ".join(links)


templates = Jinja2Templates(directory=BASE_DIR / "templates", context_processors=[_page_context])
templates.env.globals["site_name"] = get_settings().site_name
templates.env.globals["current_year"] = lambda: datetime.now().year
templates.env.globals["meta_description"] = _meta_description
templates.env.globals["local_tz_name"] = get_settings().timezone
templates.env.globals["turnstile_site_key"] = lambda: get_settings().turnstile_site_key
templates.env.filters["poster_url"] = _poster_url
templates.env.filters["person_links"] = _person_links


def _message_reactions_state(message) -> dict:
    """Reaction state for the client: the full list (with user ids, so the viewer
    can tell whether they already reacted) and per-emoji counts for display."""
    reactions = [{"emoji": r.emoji, "user_id": str(r.user_id)} for r in (message.reactions or [])]
    counts: dict[str, int] = {}
    for r in reactions:
        counts[r["emoji"]] = counts.get(r["emoji"], 0) + 1
    return {"list": reactions, "counts": counts}


templates.env.filters["message_reactions_state"] = _message_reactions_state


def _local_dt(value):
    """Convert a naive/aware UTC datetime to the site's display timezone.

    DB columns are stored naive UTC, so they are assumed UTC before conversion.
    Missing values render empty rather than failing the page.
    """
    from datetime import timezone

    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(get_settings().local_zone)


def format_local_dt(value, fmt: str) -> str:
    """Format a naive-UTC datetime in the site's display timezone (for email text)."""
    return _local_dt(value).strftime(fmt) if value else ""


def _format_dt(value):
    """Format datetime in professional 12-hour format: Dec 7, 2024, 8:01 PM."""
    dt = _local_dt(value)
    if dt is None:
        return ""
    # Built manually: %-d/%-I (no zero-pad) is glibc-only and crashes on Windows.
    hour = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    return f"{dt.strftime('%b')} {dt.day}, {dt.year}, {hour}:{dt.minute:02d} {ampm}"


def _format_date(value):
    """Date only, same style as _format_dt: Dec 7, 2024."""
    dt = _local_dt(value)
    return f"{dt.strftime('%b')} {dt.day}, {dt.year}" if dt else ""


def _format_month(value):
    """Full month and year: December 2024."""
    dt = _local_dt(value)
    return f"{dt.strftime('%B')} {dt.year}" if dt else ""


def _format_long_date(value):
    """Day, full month name and year: 7 December 2024 (profile "Joined/Member since")."""
    dt = _local_dt(value)
    return f"{dt.day} {dt.strftime('%B')} {dt.year}" if dt else ""


templates.env.filters["local_dt"] = _local_dt
templates.env.filters["format_dt"] = _format_dt
templates.env.filters["format_date"] = _format_date
templates.env.filters["format_month"] = _format_month
templates.env.filters["format_long_date"] = _format_long_date


def _from_json(value: str) -> dict:
    """Parse JSON payload string, return empty dict on error."""
    import json
    try:
        return json.loads(value) if value else {}
    except (json.JSONDecodeError, TypeError):
        return {}


templates.env.filters["from_json"] = _from_json


def _avatar_url(user) -> str:
    """Return the user's avatar URL with fallback hierarchy."""
    from app.services import avatar_service
    if user and user.avatar_url:
        return user.avatar_url
    if user:
        return avatar_service.get_default_avatar(user)
    return avatar_service.get_default_avatar(None)


def _fallback_avatar_url(user) -> str:
    """Return the fallback avatar URL for broken images."""
    from app.services import avatar_service
    if user:
        return avatar_service.get_default_avatar(user)
    return avatar_service.get_default_avatar(None)


templates.env.globals["avatar_url"] = _avatar_url
templates.env.globals["fallback_avatar_url"] = _fallback_avatar_url
