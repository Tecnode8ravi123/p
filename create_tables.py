#!/usr/bin/env python3
"""
Script to create database tables for the PLC Agents system.
This creates all required tables (users, sessions, jobs) in SQLite.
"""

import asyncio
from shared.database import engine, Base, User, Session, Job

async def create_tables():
    """Create all database tables"""
    try:
        print("Creating database tables...")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        print("✅ Database tables created successfully!")
        print("Tables created:")
        print("  - users")
        print("  - sessions")
        print("  - jobs")
    except Exception as e:
        print(f"❌ Error creating tables: {e}")
        raise

if __name__ == "__main__":
    asyncio.run(create_tables())