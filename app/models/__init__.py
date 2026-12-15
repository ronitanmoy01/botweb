# Import every model here so Alembic autogenerate and Base.metadata see all tables.
from app.models.analytics import View
from app.models.audit import AuditLog
from app.models.catalog import Category, Country, Genre, Language, Movie
from app.models.community import (
    Contribution,
    Invitation,
    PointsLedger,
    RegistrationApplication,
)
from app.models.email import EmailOutbox
from app.models.friends import FriendRequest, Friendship, UserBlock, UserPresence
from app.models.messaging import (
    Conversation,
    ConversationMember,
    Message,
    MessageDeletion,
    MessageReport,
    Notification,
    UserReport,
)
from app.models.messages import MessageEvent, MessageReaction
from app.models.redirect import SlugRedirect
from app.models.site_settings import SiteSetting
from app.models.tokens import EmailVerificationToken, PasswordResetToken
from app.models.user import User
from app.models.vault import VaultLink

__all__ = [
    "AuditLog",
    "Category",
    "Contribution",
    "Conversation",
    "ConversationMember",
    "Country",
    "EmailOutbox",
    "EmailVerificationToken",
    "FriendRequest",
    "Friendship",
    "Genre",
    "Invitation",
    "Language",
    "Message",
    "MessageDeletion",
    "MessageEvent",
    "MessageReaction",
    "MessageReport",
    "Movie",
    "Notification",
    "PasswordResetToken",
    "PointsLedger",
    "RegistrationApplication",
    "SlugRedirect",
    "User",
    "UserBlock",
    "UserPresence",
    "UserReport",
    "VaultLink",
    "View",
]
