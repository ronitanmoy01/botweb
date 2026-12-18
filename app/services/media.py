import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.avatar_service import validate_avatar_url


def image_url(raw: str, label: str, errors: list[str]) -> str | None:
    """Validate an admin-supplied image link the same way avatar URLs are validated."""
    raw = raw.strip()
    if not raw:
        return None
    url = validate_avatar_url(raw)
    if url is None:
        errors.append(f"{label} must be a valid HTTPS image URL")
    return url


def slugify(text: str) -> str:
    """Convert text to URL-safe slug: lowercase, alphanumeric + hyphens only."""
    text = text.lower().strip()
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[-\s]+", "-", text)
    return text.strip("-")


async def unique_slug(session: AsyncSession, model, base_slug: str, exclude_id=None) -> str:
    """Generate a unique slug by appending a counter if needed."""
    slug = base_slug
    counter = 1
    while True:
        stmt = select(model.id).where(model.slug == slug)
        if exclude_id is not None:
            stmt = stmt.where(model.id != exclude_id)
        existing = await session.scalar(stmt)
        if existing is None:
            return slug
        slug = f"{base_slug}-{counter}"
        counter += 1
