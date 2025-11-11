"""
Database configuration and models for PLC microservices.
Uses SQLAlchemy with async support for high performance.
PostgreSQL chosen for ACID compliance and JSON field support.
"""

#ORM Models (Object-Relational Mapping Models) are database models that map object-oriented programming classes to relational database tables. They serve as a bridge between your application code and the database, allowing you to interact with databases using object-oriented concepts instead of writing raw SQL queries.


#What is ORM?
# Object-Relational Mapping (ORM) is a programming technique that:

# Converts data between relational databases and object-oriented programming languages

# Creates a virtual object database that can be used from within the programming language

# Abstracts database operations so developers can work with objects instead of SQL

from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker
from sqlalchemy import Column, String, DateTime, Text, JSON, Boolean, Integer, ForeignKey
from sqlalchemy.dialects.postgresql import UUID
import uuid
from datetime import datetime, timezone
from pydantic_settings import BaseSettings, SettingsConfigDict

# class Settings(BaseSettings):
#     database_url: str = "postgresql+asyncpg://user:password@localhost/plc_db"
#     redis_url: str = "redis://localhost:6379"
#     jwt_secret_key: str = "your-secret-key-change-in-production"
#     jwt_algorithm: str = "HS256"
#     access_token_expire_minutes: int = 30
#     refresh_token_expire_days: int = 7
#     #
#     model_config = SettingsConfigDict(env_file=".env", extra="ignore")

#     class Config:
#         env_file = ".env"
# shared/database.py
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    # Required core
    database_url: str
    redis_url: str

    # LLM / tools (optional)
    openai_api_key: Optional[str] = None
    google_api_key: Optional[str] = None
    tavily_api_key: Optional[str] = None
    groq_api_key: Optional[str] = None
    google_custom_search_api_key: Optional[str] = None
    google_cse_id: Optional[str] = None
    gemini_base_url: Optional[str] = None
    llm_model_name: Optional[str] = None

    # Validation / NuSMV knobs (coerce env strings -> ints)
    nusmv_bin: Optional[str] = None
    nusmv_timeout_per_spec: int = 10
    max_specs_per_run: int = 5
    ltl_bmc_bound: int = 10
    
    # Debug settings
    debug: bool = False
    nusmv_ltl_mode: str = "bmc"
    max_validation_iterations: int = 3

    # IR defaults
    max_int_range: int = 100
    ir_int_default_min: int = 0
    ir_int_default_max: int = 5
    access_token_expire_minutes: int = 30
    refresh_token_expire_days:int = 7
    jwt_algorithm: str = "HS256"
    jwt_secret_key: str = "your-secret-key-change-in-production"

    # Pydantic v2 config — DO NOT also define class Config
    model_config = SettingsConfigDict(
        env_file=".env",
        # pick ONE of these depending on how strict you want to be:
        # extra="forbid",   # strict: crash on unknown env keys
        extra="ignore",     # lenient: ignore unknown env keys
    )


settings = Settings()

# Async database engine with optimized connection pool
engine = create_async_engine(
    settings.database_url, 
    echo=False,  # Disable SQL logging to reduce noise
    pool_pre_ping=True,
    pool_size=10,        # Main server gets more connections
    max_overflow=20,     # Allow more overflow for main server
    pool_recycle=3600,   # Recycle connections every hour
    pool_timeout=30      # Timeout for getting connection
)
AsyncSessionLocal = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

# Create synchronous session factory for Celery workers
from sqlalchemy.orm import sessionmaker as sync_sessionmaker
from sqlalchemy import create_engine as sync_create_engine

# Create synchronous engine for Celery workers
# Handle SQLite URLs differently (no protocol change needed)
if "sqlite" in settings.database_url:
    sync_engine = sync_create_engine(settings.database_url, echo=settings.debug)
else:
    sync_engine = sync_create_engine(
        settings.database_url.replace("postgresql+asyncpg://", "postgresql://"),
        echo=settings.debug
    )
SessionLocal = sync_sessionmaker(autocommit=False, autoflush=False, bind=sync_engine)

Base = declarative_base()

class User(Base):
    """User model for authentication and session management"""
    __tablename__ = "users"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    username = Column(String(50), unique=True, nullable=False, index=True)
    email = Column(String(100), unique=True, nullable=False, index=True)
    hashed_password = Column(String(255), nullable=False)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))

class Session(Base):
    """Session model to track user interactions across services"""
    __tablename__ = "sessions"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    service_type = Column(String(50), nullable=False)  # planning, coding, validation
    status = Column(String(20), default="active")  # active, completed, failed, cancelled
    state_data = Column(JSON)  # Store service-specific state
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None), onupdate=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    completed_at = Column(DateTime, nullable=True)

class Job(Base):
    """Job model for asynchronous task management"""
    __tablename__ = "jobs"
    
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id = Column(UUID(as_uuid=True), ForeignKey("sessions.id"), nullable=False)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    task_name = Column(String(100), nullable=False)
    task_id = Column(String(255), unique=True)  # Celery task ID
    status = Column(String(20), default="pending")  # pending, running, completed, failed
    progress = Column(Integer, default=0)  # Progress percentage
    result = Column(JSON, nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None), onupdate=lambda: datetime.now(timezone.utc).replace(tzinfo=None))

# Database dependency for dependency injection
async def get_db():
    """Dependency to get database session"""
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()

# Direct session getter for manual session management
def get_db_session():
    """Get a database session directly for manual management"""
    return AsyncSessionLocal()
