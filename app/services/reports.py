"""Message reporting: create, review, dismiss. Moderation actions are audited."""

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.messaging import Message, MessageReport, ReportStatus, UserReport
from app.models.user import User
from app.services.admin_log import log_action
from app.services import messaging


def _utcnow() -> datetime:
    """Naive UTC datetime matching repo convention (Postgres TIMESTAMP WITHOUT TIME ZONE)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def create_user_report(session: AsyncSession, reporter: User, reported_user_id: uuid.UUID, reason: str) -> tuple[UserReport | None, str]:
    """Report a member's profile. Self-reports and inactive targets are refused."""
    if reporter.id == reported_user_id:
        return None, "You cannot report yourself."
    target = await session.get(User, reported_user_id)
    if target is None or not target.is_active:
        return None, "Member not found."
    reason = reason.strip()
    if not reason:
        return None, "A reason is required."
    report = UserReport(reporter_id=reporter.id, reported_user_id=reported_user_id, reason=reason[:500])
    session.add(report)
    await session.commit()
    return report, ""


async def list_pending_user_reports(session: AsyncSession) -> list[UserReport]:
    return list(
        (
            await session.scalars(
                select(UserReport)
                .where(UserReport.status == ReportStatus.PENDING)
                .order_by(UserReport.created_at.asc())
            )
        ).all()
    )


async def review_user_report(
    session: AsyncSession, moderator: User, report_id: uuid.UUID, resolve: bool, note: str
) -> tuple[bool, str]:
    report = await session.get(UserReport, report_id)
    if report is None or report.status != ReportStatus.PENDING:
        return False, "Report not found or already handled."
    report.status = ReportStatus.RESOLVED if resolve else ReportStatus.DISMISSED
    report.reviewed_by = moderator.id
    report.review_note = note.strip()[:500]
    report.reviewed_at = _utcnow()
    log_action(
        session, moderator, "user_report.review", str(report.id), f"{'resolved' if resolve else 'dismissed'}: {report.review_note}"
    )
    await session.commit()
    return True, "User report reviewed."


async def create_report(session: AsyncSession, reporter: User, message_id: uuid.UUID, reason: str) -> tuple[MessageReport | None, str]:
    message = await session.get(Message, message_id)
    if message is None:
        return None, "Message not found."
    if await messaging.member_of(session, message.conversation_id, reporter.id) is None:
        return None, "You can only report messages in your own conversations."
    existing = await session.scalar(
        select(MessageReport).where(MessageReport.message_id == message_id, MessageReport.reporter_id == reporter.id)
    )
    if existing is not None:
        return None, "You already reported this message."
    report = MessageReport(message_id=message_id, reporter_id=reporter.id, reason=reason.strip()[:500])
    session.add(report)
    await session.commit()
    return report, ""


async def list_pending(session: AsyncSession) -> list[MessageReport]:
    return list(
        (
            await session.scalars(
                select(MessageReport)
                .where(MessageReport.status == ReportStatus.PENDING)
                .order_by(MessageReport.created_at.asc())
            )
        ).all()
    )


async def review(
    session: AsyncSession, moderator: User, report_id: uuid.UUID, resolve: bool, note: str
) -> tuple[bool, str]:
    report = await session.get(MessageReport, report_id)
    if report is None or report.status != ReportStatus.PENDING:
        return False, "Report not found or already handled."
    report.status = ReportStatus.RESOLVED if resolve else ReportStatus.DISMISSED
    report.reviewed_by = moderator.id
    report.review_note = note.strip()[:500]
    report.reviewed_at = _utcnow()
    # Queue the audit row before commit: log_action does not commit on its own.
    log_action(
        session, moderator, "message_report.review", str(report.id), f"{'resolved' if resolve else 'dismissed'}: {report.review_note}"
    )
    await session.commit()
    return True, "Report reviewed."
