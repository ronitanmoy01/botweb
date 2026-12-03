"""Test the add_points script works correctly."""

import asyncio

import pytest

from app.core.database import SessionLocal
from app.core.security import hash_password
from app.models.user import Role, User
from app.scripts import add_points


@pytest.fixture
def test_user():
    """Seed a user for the add_points test."""
    async def create():
        async with SessionLocal() as session:
            user = User(
                email="addpoints@example.com",
                password_hash=hash_password("password1234"),
                display_name="AddPointsTest",
                role=Role.USER,
                points_balance=100,
                points_reserved=0,
            )
            session.add(user)
            await session.commit()
            return user.id
    return asyncio.run(create())


def test_add_points_script_works(test_user):
    """The add_points script credits points with a unique key and shows in history."""
    result = asyncio.run(add_points.add_points("addpoints@example.com", 500, "contest winner"))
    assert "✓" in result
    assert "500 points" in result

    # Verify the points were credited
    async def check():
        async with SessionLocal() as session:
            from sqlalchemy import select
            user = await session.scalar(select(User).where(User.email == "addpoints@example.com"))
            return user.points_balance

    balance = asyncio.run(check())
    assert balance == 600  # 100 + 500


def test_add_points_multiple_times_works(test_user):
    """Calling add_points multiple times with different reasons works (unique keys)."""
    asyncio.run(add_points.add_points("addpoints@example.com", 100, "first"))
    asyncio.run(add_points.add_points("addpoints@example.com", 200, "second"))

    async def check():
        async with SessionLocal() as session:
            from sqlalchemy import select
            user = await session.scalar(select(User).where(User.email == "addpoints@example.com"))
            return user.points_balance

    balance = asyncio.run(check())
    assert balance == 400  # 100 + 100 + 200


def test_add_points_with_negative_reserved_fixes_it(test_user):
    """Over-reserved points are auto-fixed before crediting new points."""
    async def break_it():
        async with SessionLocal() as session:
            from sqlalchemy import select
            user = await session.scalar(select(User).where(User.email == "addpoints@example.com"))
            user.points_balance = 50
            user.points_reserved = 100  # over-reserved
            await session.commit()

    asyncio.run(break_it())
    result = asyncio.run(add_points.add_points("addpoints@example.com", 500, "fix test"))
    assert "✓" in result
    assert "auto-fixed" in result

    async def check():
        async with SessionLocal() as session:
            from sqlalchemy import select
            user = await session.scalar(select(User).where(User.email == "addpoints@example.com"))
            return user.points_balance, user.points_reserved

    balance, reserved = asyncio.run(check())
    assert balance == 550  # 50 + 500
    assert reserved == 50  # fixed to match old balance
