"""
# Celery configuration for distributed task processing.
# Handles long-running AI agent tasks with progress tracking.
# """
# #Big picture: this file creates a Celery app that runs your long PLC agent tasks in the background. It also updates the Jobs table in Postgres when tasks start, succeed, or fail—so your API/UI can show real-time status.
# from celery import Celery

# from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
# from sqlalchemy.orm import sessionmaker
# from .database import settings, Job 
# from datetime import datetime
# import asyncio
# import uuid
# from celery.signals import task_prerun, task_postrun, task_failure, task_success

# from sqlalchemy import select, update

# # Create Celery instance
# celery_app = Celery(
#     "plc_workers",
#     broker=settings.redis_url, #Redis (queue) → tasks get sent here.
#     backend=settings.redis_url, #where task results/status are stored (also Redis here).
#     include=[
#         'planning_agent.tasks',
#         'coding_agent.tasks', 
#         'validation_debugging.tasks',
#         'full_pipeline.tasks'
#     ]
# )

# # Celery configuration
# celery_app.conf.update(
#     task_serializer='json',
#     accept_content=['json'],
#     result_serializer='json',
#     timezone='UTC',
#     enable_utc=True,
#     task_track_started=True,
#     task_time_limit=30 * 60,  # 30 minutes max per task
#     task_soft_time_limit=25 * 60,  # 25 minutes soft limit , soft warning after 25 minutes.
#     worker_prefetch_multiplier=1, #each worker only takes one task at a time
#     task_acks_late=True, #task is acknowledged after finishing, so if worker crashes mid-way → another worker retries it.
#     worker_max_tasks_per_child=50,
# )

# # Async database setup for Celery tasks
# engine = create_async_engine(settings.database_url)
# AsyncSessionLocal = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

# class DatabaseManager:
#     """Helper class for database operations in Celery tasks"""
    
#     @staticmethod
#     async def update_job_status(job_id: str, status: str, progress: int = None, 
#                               result: dict = None, error_message: str = None):
#         """Update job status in database"""
#         async with AsyncSessionLocal() as session:
#             try:
#                 result_query = await session.execute(
#                     select(Job).where(Job.id == job_id)
#                 )
#                 job = result_query.scalar_one_or_none()
                
#                 if job:
#                     job.status = status
#                     if progress is not None:
#                         job.progress = progress
#                     if result is not None:
#                         job.result = result
#                     if error_message is not None:
#                         job.error_message = error_message
                    
#                     if status == "running" and not job.started_at:
#                         job.started_at = datetime.utcnow()
#                     elif status in ["completed", "failed"]:
#                         job.completed_at = datetime.utcnow()
                    
#                     await session.commit()
#             except Exception as e:
#                 await session.rollback()
#                 print(f"Error updating job status: {e}")

# # Celery signal handlers
# # @task_prerun.connect
# # def task_prerun_handler(task_id, task, *args, **kwargs):
# #     """Called before task execution"""
# #     print(f"Task {task.name}[{task_id}] is starting...")
    
# #     # Update job status to running
# #     job_id = kwargs.get('job_id') or (args[0] if args else None)
# #     if job_id:
# #         asyncio.run(DatabaseManager.update_job_status(job_id, "running", 0))

# # @task_postrun.connect
# # def task_postrun_handler(task_id, task, *args, **kwargs):
# #     """Called after task execution"""
# #     print(f"Task {task.name}[{task_id}] completed")

# # @task_failure.connect
# # def task_failure_handler(task_id, exception, traceback, einfo):
# #     """Called when task fails"""
# #     print(f"Task {task_id} failed: {exception}")
    
# #     # Try to extract job_id from task args and update status
# #     # This would need to be customized based on your task signatures
# #     asyncio.run(DatabaseManager.update_job_status(
# #         task_id, "failed", error_message=str(exception)
# #     ))


# @task_prerun.connect(weak=False)
# def _on_task_prerun(sender=None, task_id=None, task=None, args=None, kwargs=None, **extra):
#     # Optional: mark job as running at t0
#     try:
#         async def _mark_running():
#             async with AsyncSessionLocal() as db:
#                 await db.execute(
#                     update(Job)
#                     .where(Job.task_id == str(task_id))
#                     .values(status="running", updated_at=datetime.utcnow())
#                 )
#                 await db.commit()
#         import asyncio; asyncio.run(_mark_running())
#     except Exception:
#         # don't crash on signal
#         pass


# @task_postrun.connect(weak=False)
# def _on_task_postrun(sender=None, task_id=None, task=None, args=None, kwargs=None, retval=None, state=None, **extra):
#     # Optional: if Celery didn’t set completed/failed explicitly, you can set a generic postrun state here.
#     # Most of the time, your tasks already set status/progress, so we leave this as no-op.
#     pass


# @task_success.connect(weak=False)
# def _on_task_success(sender=None, result=None, **extra):
#     # Celery doesn’t always pass task_id here consistently across versions; prefer postrun or your own task code
#     # If you need it, you can fetch task_id via `extra.get("task_id")`
#     task_id = extra.get("task_id")
#     if not task_id:
#         return
#     try:
#         async def _mark_success():
#             async with AsyncSessionLocal() as db:
#                 await db.execute(
#                     update(Job)
#                     .where(Job.task_id == str(task_id))
#                     .values(status="completed", progress=100, updated_at=datetime.utcnow())
#                 )
#                 await db.commit()
#         import asyncio; asyncio.run(_mark_success())
#     except Exception:
#         pass


# @task_failure.connect(weak=False)
# def _on_task_failure(
#     sender=None,
#     task_id=None,
#     exception=None,
#     args=None,
#     kwargs=None,
#     traceback=None,
#     einfo=None,
#     **extra,
# ):
#     # This signature accepts **kwargs, which fixes your crash.
#     try:
#         async def _mark_failed():
#             async with AsyncSessionLocal() as db:
#                 await db.execute(
#                     update(Job)
#                     .where(Job.task_id == str(task_id))
#                     .values(
#                         status="failed",
#                         error_message=str(exception)[:1000],
#                         updated_at=datetime.utcnow(),
#                     )
#                 )
#                 await db.commit()
#         import asyncio; asyncio.run(_mark_failed())
#     except Exception:
#         # never raise from a signal handler
#         pass





"""
Celery app wiring for PLC agents: broker/backend, worker config, DB updates, signals.
"""

import json
import logging
from datetime import datetime, timezone

from celery import Celery
from celery.signals import task_prerun, task_postrun, task_failure, task_success, worker_process_init
# from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy.orm import sessionmaker
from sqlalchemy import update, select

import redis

from .database import settings, Job  # import Base models & settings
import asyncio
import threading

_WORKER_LOOP = None
_LOOP_LOCK = threading.Lock()

def run_async(coro):
    """Run a coroutine on the worker's persistent loop."""
    global _WORKER_LOOP
    
    with _LOOP_LOCK:
        # Check if we need to create or recreate the loop
        if _WORKER_LOOP is None or _WORKER_LOOP.is_closed():
            _WORKER_LOOP = asyncio.new_event_loop()
            asyncio.set_event_loop(_WORKER_LOOP)
    
    try:
        return _WORKER_LOOP.run_until_complete(coro)
    except (RuntimeError, ValueError) as e:
        # If the loop is corrupted, recreate it
        if "closed" in str(e).lower() or "kqueue" in str(e).lower():
            with _LOOP_LOCK:
                _WORKER_LOOP = asyncio.new_event_loop()
                asyncio.set_event_loop(_WORKER_LOOP)
            return _WORKER_LOOP.run_until_complete(coro)
        else:
            raise

log = logging.getLogger(__name__)

# ---- Celery app ----
# Try to create Celery app, fallback to None if Redis unavailable
try:
    celery_app = Celery(
        "plc_workers",
        broker=settings.redis_url,
        backend=settings.redis_url,
        include=[
            "planning_agent.tasks",
            "coding_agent.tasks",
            "validation_debugging.tasks",
            "full_pipeline.tasks",
        ],
    )
    celery_available = True
except Exception as e:
    print(f"Celery/Redis unavailable: {e}")
    celery_app = None
    celery_available = False

celery_app.conf.update(
    task_serializer="json",
    task_ignore_result=True, 
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_time_limit=30 * 60,
    task_soft_time_limit=25 * 60,
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    worker_max_tasks_per_child=50,
    # optional:
    # task_routes={
    #   "planning_agent.tasks.*": {"queue": "planning"},
    #   "coding_agent.tasks.*": {"queue": "coding"},
    #   "validation_debugging.tasks.*": {"queue": "validation"},
    # },
)

# ---- Worker-local async DB ----
# Separate engine for Celery workers to avoid conflicts with FastAPI server
_engine = create_async_engine(
    settings.database_url, 
    pool_pre_ping=True,
    future=True,
    pool_size=5,           # Limit connection pool size
    max_overflow=10,        # Allow some overflow
    pool_recycle=3600,      # Recycle connections every hour
    pool_timeout=30,        # Timeout for getting connection
    echo=False              # Disable SQL logging to reduce noise
)
WorkerSessionLocal = async_sessionmaker(
    bind=_engine, 
    expire_on_commit=False, 
    autoflush=False, 
    autocommit=False
)
# ---- Optional: pub/sub for live WS updates ----
_redis = redis.from_url(settings.redis_url, decode_responses=True)

# Connection cleanup functions
async def cleanup_worker_connections():
    """Clean up database connections for Celery workers"""
    try:
        await _engine.dispose()
    except Exception as e:
        print(f"Warning: Error disposing worker engine: {e}")

# Register cleanup on worker shutdown
from celery.signals import worker_shutting_down

@worker_shutting_down.connect
def cleanup_on_shutdown(sender=None, **kwargs):
    """Clean up connections when worker shuts down"""
    import asyncio
    try:
        asyncio.run(cleanup_worker_connections())
    except Exception as e:
        print(f"Warning: Error during worker shutdown cleanup: {e}")

def publish_progress(job_id: str, payload: dict):
    """Publish JSON payload for job progress (optional, used by WS layer)."""
    try:
        _redis.publish(f"jobs:{job_id}", json.dumps(payload))
    except Exception as e:
        log.warning("publish_progress failed for job_id=%s: %s", job_id, e)

class DatabaseManager:
    """Helper for updating Jobs in Postgres from Celery worker."""

    @staticmethod
    async def update_job_status(
        job_id: str,
        status: str,
        progress: int | None = None,
        result: dict | None = None,
        error_message: str | None = None,
        task_id: str | None = None,
    ):
        async with WorkerSessionLocal() as db:
            try:
                # Convert job_id string to UUID if needed
                if isinstance(job_id, str):
                    try:
                        job_uuid = uuid.UUID(job_id)
                    except ValueError:
                        log.error(f"Invalid UUID format for job_id: {job_id}")
                        return
                else:
                    job_uuid = job_id

                q = await db.execute(select(Job).where(Job.id == job_uuid))
                job = q.scalar_one_or_none()
                if not job:
                    return
                job.status = status
                if progress is not None:
                    job.progress = progress
                if result is not None:
                    job.result = result
                if error_message is not None:
                    job.error_message = error_message
                if task_id and not job.task_id:
                    job.task_id = task_id

                now = datetime.now(timezone.utc).replace(tzinfo=None)
                # if you added updated_at in model, it will auto-update
                if status == "running" and not job.started_at:
                    job.started_at = now
                elif status in ("completed", "failed"):
                    job.completed_at = now

                await db.commit()
            except Exception as e:
                await db.rollback()
                log.exception("update_job_status failed for job_id=%s: %s", job_id, e)

# ---- Celery signals ----
# @task_prerun.connect(weak=False)
# def _on_task_prerun(sender=None, task_id=None, task=None, args=None, kwargs=None, **extra):
#     try:
#         async def _mark_running():
#             async with WorkerSessionLocal() as db:
#                 await db.execute(
#                     update(Job)
#                     .where(Job.task_id == str(task_id))
#                     .values(status="running", updated_at=datetime.utcnow())
#                 )
#                 await db.commit()
#         import asyncio; asyncio.run(_mark_running())
#     except Exception as e:
#         log.warning("task_prerun handler failed: %s", e)

# @task_postrun.connect(weak=False)
# def _on_task_postrun(sender=None, task_id=None, task=None, args=None, kwargs=None, retval=None, state=None, **extra):
#     # optional: no-op (your tasks and success/failure hooks do the final state)
#     pass

# @task_success.connect(weak=False)
# def _on_task_success(sender=None, result=None, **extra):
#     task_id = extra.get("task_id")
#     if not task_id:
#         return
#     try:
#         async def _mark_success():
#             async with WorkerSessionLocal() as db:
#                 await db.execute(
#                     update(Job)
#                     .where(Job.task_id == str(task_id))
#                     .values(status="completed", progress=100, updated_at=datetime.utcnow())
#                 )
#                 await db.commit()
#         import asyncio; asyncio.run(_mark_success())
#     except Exception as e:
#         log.warning("task_success handler failed: %s", e)

# @task_failure.connect(weak=False)
# def _on_task_failure(sender=None, task_id=None, exception=None, args=None, kwargs=None, traceback=None, einfo=None, **extra):
#     try:
#         async def _mark_failed():
#             async with WorkerSessionLocal() as db:
#                 await db.execute(
#                     update(Job)
#                     .where(Job.task_id == str(task_id))
#                     .values(
#                         status="failed",
#                         error_message=str(exception)[:1000],
#                         updated_at=datetime.utcnow(),
#                     )
#                 )
#                 await db.commit()
#         import asyncio; asyncio.run(_mark_failed())
#     except Exception as e:
#         log.warning("task_failure handler failed: %s", e)

# Commented out signal handlers to avoid conflicts with task-level progress updates
# Tasks will handle their own progress and status updates
# from celery import signals

# @signals.task_prerun.connect
# def _on_task_prerun(sender=None, task_id=None, task=None, args=None, kwargs=None, **extras):
#     job_id = kwargs.get("job_id")
#     user_id = kwargs.get("user_id")
#     if job_id:
#         run_async(DatabaseManager.update_job_status(
#             job_id=job_id,
#             status="running",
#             progress=5,
#             error_message="Task started"
#         ))

# @signals.task_postrun.connect
# def _on_task_postrun(sender=None, task_id=None, retval=None, state=None, args=None, kwargs=None, **extras):
#     job_id = kwargs.get("job_id")
#     if job_id:
#         run_async(DatabaseManager.update_job_status(
#             job_id=job_id,
#             status="completed",
#             progress=100,
#             error_message="Task finished"
#         ))

# @signals.task_failure.connect
# def _on_task_failure(sender=None, task_id=None, exception=None, args=None, kwargs=None, einfo=None, **extras):
#     job_id = kwargs.get("job_id")
#     if job_id:
#         run_async(DatabaseManager.update_job_status(
#             job_id=job_id,
#             status="failed",
#             progress=0,
#             error_message=f"Task failed: {exception}",
#         ))

# Worker process initialization
@worker_process_init.connect
def init_worker_process(sender=None, **kwargs):
    """Initialize the event loop for each worker process."""
    global _WORKER_LOOP
    with _LOOP_LOCK:
        _WORKER_LOOP = asyncio.new_event_loop()
        asyncio.set_event_loop(_WORKER_LOOP)
    log.info("Worker process initialized with new event loop")