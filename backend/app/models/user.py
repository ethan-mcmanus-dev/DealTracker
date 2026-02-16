"""
User model for authentication and user management.

Stores user credentials and profile information.
"""

from datetime import datetime, timezone

from sqlalchemy import Boolean, Column, DateTime, Integer, String
from sqlalchemy.orm import relationship

from app.db.database import Base


class User(Base):
    """
    User account model.

    Supports both email/password and OAuth authentication.
    OAuth users (e.g. Google) will have oauth_provider set and
    hashed_password will be null.
    """

    __tablename__ = "user"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True, nullable=False)
    hashed_password = Column(String, nullable=True)  # Null for OAuth-only users
    full_name = Column(String, nullable=True)
    avatar_url = Column(String, nullable=True)
    oauth_provider = Column(String, nullable=True)  # "google" or null for email/password
    oauth_provider_id = Column(String, nullable=True)  # Provider's unique user ID
    is_active = Column(Boolean, default=True, nullable=False)
    is_superuser = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc), nullable=False)
    updated_at = Column(
        DateTime,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    # Relationships
    preferences = relationship("UserPreference", back_populates="user", cascade="all, delete-orphan", uselist=False)
