import uuid
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.database import get_session
from app.core.ratelimit import auth_only, limit
from app.dependencies.auth import check_csrf, get_current_user
from app.models.catalog import Comment, Favorite, Movie, MovieStatus, Review, Series, Watchlist
from app.models.user import User

router = APIRouter(include_in_schema=False)

_TITLE_MAX = 200
_CONTENT_MAX = 2000


def _safe_next(value: str) -> str:
    """Only allow same-site relative paths as redirect targets (blocks open redirects)."""
    if not value or "\\" in value or any(ord(ch) < 32 for ch in value):
        return "/"
    parsed = urlparse(value)
    if parsed.scheme or parsed.netloc or not value.startswith("/"):
        return "/"
    return value


async def social_context(session: AsyncSession, user: User | None, kind: str, item) -> dict:
    """Approved reviews/comments plus the viewer's favorite/watchlist state for a movie or series detail page."""
    fk = f"{kind}_id"
    reviews = (
        await session.scalars(
            select(Review)
            .where(getattr(Review, fk) == item.id, Review.is_approved.is_(True), Review.is_hidden.is_(False))
            .options(selectinload(Review.author))
            .order_by(Review.created_at.desc())
        )
    ).all()
    comments = (
        await session.scalars(
            select(Comment)
            .where(getattr(Comment, fk) == item.id, Comment.is_approved.is_(True), Comment.is_hidden.is_(False))
            .options(selectinload(Comment.author))
            .order_by(Comment.created_at.desc())
        )
    ).all()

    # Calculate community rating (average of all reviews)
    community_rating = 0
    community_votes = len(reviews)
    if community_votes > 0:
        community_rating = round(sum(r.rating for r in reviews) / community_votes)

    is_favorite = in_watchlist = False
    user_rating = None
    if user:
        is_favorite = await _has(session, Favorite, user, fk, item)
        in_watchlist = await _has(session, Watchlist, user, fk, item)
        existing = await session.scalar(select(Review).where(Review.user_id == user.id, getattr(Review, fk) == item.id))
        if existing:
            user_rating = int(existing.rating)

    return {
        "reviews": reviews,
        "comments": comments,
        "is_favorite": is_favorite,
        "in_watchlist": in_watchlist,
        "community_rating": community_rating,
        "community_votes": community_votes,
        "user_rating": user_rating,
    }


async def _has(session: AsyncSession, model, user: User, fk: str, item) -> bool:
    return await session.scalar(select(model.id).where(model.user_id == user.id, getattr(model, fk) == item.id)) is not None


async def _published(session: AsyncSession, kind: str, slug: str):
    model = Movie if kind == "movie" else Series
    return await session.scalar(select(model).where(model.slug == slug, model.status == MovieStatus.PUBLISHED))


def _back(kind: str, slug: str) -> str:
    return f"/{kind}/{slug}/"


async def _submit_review(request: Request, session: AsyncSession, user: User, kind: str, slug: str, rating: str, csrf_token: str):
    """Submit a rating (no title or content needed)."""
    check_csrf(request, csrf_token)
    item = await _published(session, kind, slug)
    if item is None:
        return RedirectResponse("/", status_code=303)
    try:
        score = float(rating)
    except ValueError:
        score = 0.0
    if not 10 <= score <= 100:
        request.session["flash_message"] = "Rating must be between 10 and 100%."
        return RedirectResponse(_back(kind, slug), status_code=303)

    # Check if user already rated this item
    existing = await session.scalar(
        select(Review).where(Review.user_id == user.id, getattr(Review, f"{kind}_id") == item.id)
    )
    if existing:
        # Update existing rating
        existing.rating = score
    else:
        # Create new rating
        session.add(Review(user_id=user.id, **{f"{kind}_id": item.id}, rating=score, title="", content="", is_approved=True))

    await session.commit()
    request.session["flash_message"] = "Rating submitted!"
    return RedirectResponse(_back(kind, slug), status_code=303)


async def _submit_comment(request: Request, session: AsyncSession, user: User, kind: str, slug: str, content: str, csrf_token: str, next_url: str = ""):
    check_csrf(request, csrf_token)
    item = await _published(session, kind, slug)
    if item is None:
        return RedirectResponse("/", status_code=303)
    content = content.strip()
    if not content or len(content) > _CONTENT_MAX:
        request.session["flash_message"] = f"Comment must be between 1 and {_CONTENT_MAX} characters."
        return RedirectResponse(next_url or _back(kind, slug), status_code=303)
    session.add(Comment(author_id=user.id, content=content, is_approved=False, **{f"{kind}_id": item.id}))
    await session.commit()
    request.session["flash_message"] = "Thanks! Your comment will appear after moderation."
    return RedirectResponse(_safe_next(next_url) if next_url else _back(kind, slug), status_code=303)


@router.post("/ratings/{review_id}/delete/", response_model=None)
@limit("20/minute", key_func=auth_only, scope="rating_delete")
async def delete_review(
    request: Request,
    review_id: uuid.UUID,
    next: str = Form(""),
    csrf_token: str = Form(""),
    user: User | None = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    if not user:
        return RedirectResponse("/login/", status_code=303)
    check_csrf(request, csrf_token)
    review = await session.get(Review, review_id)
    if review and review.user_id == user.id:
        await session.delete(review)
        await session.commit()
        request.session["flash_message"] = "Rating deleted."
    return RedirectResponse(_safe_next(next) if next else "/profile/", status_code=303)


@router.post("/comments/{comment_id}/edit/", response_model=None)
@limit("20/minute", key_func=auth_only, scope="comment_edit")
async def edit_comment(
    request: Request,
    comment_id: uuid.UUID,
    content: str = Form(""),
    next: str = Form(""),
    csrf_token: str = Form(""),
    user: User | None = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    if not user:
        return RedirectResponse("/login/", status_code=303)
    check_csrf(request, csrf_token)
    comment = await session.get(Comment, comment_id)
    if not comment or comment.author_id != user.id:
        return RedirectResponse("/", status_code=303)
    content = content.strip()
    if not content or len(content) > _CONTENT_MAX:
        request.session["flash_message"] = f"Comment must be between 1 and {_CONTENT_MAX} characters."
        return RedirectResponse(_safe_next(next) if next else "/profile/", status_code=303)
    comment.content = content
    await session.commit()
    request.session["flash_message"] = "Comment updated."
    return RedirectResponse(_safe_next(next) if next else "/profile/", status_code=303)


@router.post("/comments/{comment_id}/delete/", response_model=None)
@limit("20/minute", key_func=auth_only, scope="comment_delete")
async def delete_comment(
    request: Request,
    comment_id: uuid.UUID,
    next: str = Form(""),
    csrf_token: str = Form(""),
    user: User | None = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    if not user:
        return RedirectResponse("/login/", status_code=303)
    check_csrf(request, csrf_token)
    comment = await session.get(Comment, comment_id)
    if comment and comment.author_id == user.id:
        await session.delete(comment)
        await session.commit()
        request.session["flash_message"] = "Comment deleted."
    return RedirectResponse(_safe_next(next) if next else "/profile/", status_code=303)


@router.post("/movie/{slug}/rate/", response_model=None)
@limit("10/hour", key_func=auth_only, scope="review_submit", error_message="Too many reviews. Try again later.")
async def movie_rate_add(
    request: Request,
    slug: str,
    rating: str = Form(""),
    csrf_token: str = Form(""),
    user: User | None = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    if not user:
        return RedirectResponse("/login/", status_code=303)
    return await _submit_review(request, session, user, "movie", slug, rating, csrf_token)


@router.post("/series/{slug}/rate/", response_model=None)
@limit("10/hour", key_func=auth_only, scope="review_submit", error_message="Too many reviews. Try again later.")
async def series_rate_add(
    request: Request,
    slug: str,
    rating: str = Form(""),
    csrf_token: str = Form(""),
    user: User | None = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    if not user:
        return RedirectResponse("/login/", status_code=303)
    return await _submit_review(request, session, user, "series", slug, rating, csrf_token)


@router.post("/movie/{slug}/comments/", response_model=None)
@limit("15/minute;100/hour", key_func=auth_only, scope="comment_submit", error_message="You're commenting too fast. Slow down a little.")
async def movie_comment_add(
    request: Request,
    slug: str,
    content: str = Form(""),
    next: str = Form(""),
    csrf_token: str = Form(""),
    user: User | None = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    if not user:
        return RedirectResponse("/login/", status_code=303)
    return await _submit_comment(request, session, user, "movie", slug, content, csrf_token, next)


@router.post("/series/{slug}/comments/", response_model=None)
@limit("15/minute;100/hour", key_func=auth_only, scope="comment_submit", error_message="You're commenting too fast. Slow down a little.")
async def series_comment_add(
    request: Request,
    slug: str,
    content: str = Form(""),
    next: str = Form(""),
    csrf_token: str = Form(""),
    user: User | None = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    if not user:
        return RedirectResponse("/login/", status_code=303)
    return await _submit_comment(request, session, user, "series", slug, content, csrf_token, next)
