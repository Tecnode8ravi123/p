"""
WebSocket connection manager for real-time updates.
Handles connections per user and broadcasts job progress updates.
"""
from typing import Dict, List, Set
from fastapi import WebSocket, WebSocketDisconnect
import json
import redis
from redis import asyncio as aioredis
from datetime import datetime
import asyncio
from .database import settings

# Try to use fakeredis for development if Redis connection fails
try:
    import fakeredis.aioredis
    import fakeredis
    FAKE_REDIS_AVAILABLE = True
except ImportError:
    FAKE_REDIS_AVAILABLE = False

class ConnectionManager:
    """Manages WebSocket connections for real-time updates"""
    
    def __init__(self):
        # Store active connections: user_id -> List[WebSocket]
        self.active_connections: Dict[str, List[WebSocket]] = {}
        # Track sessions per user: user_id -> Set[session_id]
        self.user_sessions: Dict[str, Set[str]] = {}
        # Redis client for pub/sub
        self._lock = asyncio.Lock()
        
        # Try to connect to Redis, fallback to fakeredis for development
        try:
            self.redis_client = aioredis.from_url(settings.redis_url, decode_responses=True)
            self.is_fake_redis = False
        except Exception as e:
            if FAKE_REDIS_AVAILABLE:
                print(f"Redis connection failed, using fakeredis for development: {e}")
                self.redis_client = fakeredis.aioredis.FakeRedis(decode_responses=True)
                self.is_fake_redis = True
            else:
                print(f"Redis connection failed and fakeredis not available: {e}")
                raise e
                
        self.pubsub = self.redis_client.pubsub()

    async def start_subscriber(self):
        """Run this on app startup: subscribe and dispatch messages."""
        await self.pubsub.subscribe("websocket_updates")
        asyncio.create_task(self._dispatch_loop())

    async def _dispatch_loop(self):
        async for message in self.pubsub.listen():
            if message.get("type") != "message":
                continue
            try:
                data = json.loads(message["data"])
                user_id = data.get("user_id")
                if not user_id:
                    continue
                # forward as-is
                await self.send_personal_message(data, user_id)
            except Exception as e:
                print("PubSub dispatch error:", e)

    
    async def connect(self, websocket: WebSocket, user_id: str):
        """Accept new WebSocket connection"""
        await websocket.accept()
        
        if user_id not in self.active_connections:
            self.active_connections[user_id] = []
        
        self.active_connections[user_id].append(websocket)
        print(f"User {user_id} connected. Total connections: {len(self.active_connections[user_id])}")
    
    def disconnect(self, websocket: WebSocket, user_id: str):
        async def _remove():
            async with self._lock:
                conns = self.active_connections.get(user_id, [])
                if websocket in conns:
                    conns.remove(websocket)
                if not conns and user_id in self.active_connections:
                    del self.active_connections[user_id]
                    self.user_sessions.pop(user_id, None)
        asyncio.create_task(_remove())
        
        print(f"User {user_id} disconnected")
    
    async def send_personal_message(self, message: dict, user_id: str):
        payload = json.dumps(message)
        async with self._lock:
            sockets = list(self.active_connections.get(user_id, []))
        dead = []
        for ws in sockets:
            try:
                await ws.send_text(payload)
            except Exception:
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    if ws in self.active_connections.get(user_id, []):
                        self.active_connections[user_id].remove(ws)

    
    async def send_session_update(self, session_id: str, user_id: str, update: dict):
        """Send session-specific update"""
        message = {
            "type": "session_update",
            "session_id": session_id,
            "data": update
        }
        await self.send_personal_message(message, user_id)
    
    async def send_job_progress(self, job_id: str, user_id: str, progress: int, 
                              status: str, message: str = None):
        """Send job progress update"""
        update = {
            "type": "job_progress",
            "job_id": job_id,
            "progress": progress,
            "status": status,
            "message": message,
            "timestamp": str(asyncio.get_event_loop().time())
        }
        await self.send_personal_message(update, user_id)
    
    def add_user_session(self, user_id: str, session_id: str):
        """Track session for user"""
        if user_id not in self.user_sessions:
            self.user_sessions[user_id] = set()
        self.user_sessions[user_id].add(session_id)
    
    def remove_user_session(self, user_id: str, session_id: str):
        """Remove session tracking"""
        if user_id in self.user_sessions:
            self.user_sessions[user_id].discard(session_id)
    
    async def broadcast_system_message(self, message: dict):
        """Broadcast message to all connected users"""
        for user_id in self.active_connections:
            await self.send_personal_message(message, user_id)

# Global connection manager instance
manager = ConnectionManager()

class WebSocketNotifier:
    """Helper class for sending WebSocket notifications from tasks"""
    
    @staticmethod
    def publish_job_update(user_id: str, job_id: str, progress: int, 
                          status: str, message: str = None):
        """Publish job update to Redis for WebSocket delivery"""
        try:
            redis_client = redis.from_url(settings.redis_url, decode_responses=True)
        except Exception as e:
            if FAKE_REDIS_AVAILABLE:
                print(f"Using fakeredis for publish_job_update: {e}")
                redis_client = fakeredis.FakeRedis(decode_responses=True)
            else:
                print(f"Redis not available, skipping job update: {e}")
                return
        
        update_data = {
            "type": "job_progress", 
            "user_id": user_id,
            "job_id": job_id,
            "progress": progress,
            "status": status,
            "message": message
        }
        
        # Publish to Redis channel
        redis_client.publish("websocket_updates", json.dumps(update_data))
