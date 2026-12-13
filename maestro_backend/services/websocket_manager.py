"""
Centralized WebSocket Manager for handling all WebSocket connections.
Provides thread-safe connection management and per-connection message queuing.

Threading model: all connection state (the registries, the asyncio.Lock and the
per-connection queues) belongs to the main (uvicorn) event loop. Missions run in
worker threads with their own event loops; any public send_* call made from such
a thread/loop is handed off to the main loop with run_coroutine_threadsafe, so
asyncio primitives are never touched from a foreign loop.
"""
import asyncio
import json
import logging
import os
import time
import uuid
from typing import Dict, Set, Optional, Any, List
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from collections import defaultdict
import threading
from fastapi import WebSocket, WebSocketDisconnect

logger = logging.getLogger(__name__)

# Seconds a single send may take before the client is considered dead
SEND_TIMEOUT_SECONDS = float(os.getenv("WS_SEND_TIMEOUT_SECONDS", "10"))
# Maximum number of undelivered messages buffered per connection
CONNECTION_QUEUE_SIZE = int(os.getenv("WS_CONNECTION_QUEUE_SIZE", "1000"))


async def _with_timeout(coro, timeout: float):
    """
    Like asyncio.wait_for, but never swallows a cancellation of the caller
    (wait_for can on Python < 3.12 when the inner call finishes at the same moment).
    """
    task = asyncio.ensure_future(coro)
    try:
        done, _ = await asyncio.wait({task}, timeout=timeout)
    except asyncio.CancelledError:
        task.cancel()
        raise
    if not done:
        task.cancel()
        raise asyncio.TimeoutError()
    return task.result()


def _log_future_exception(fut) -> None:
    """Done-callback for fire-and-forget futures: log instead of losing exceptions."""
    try:
        if fut.cancelled():
            return
        exc = fut.exception()
        if exc is not None:
            logger.error(f"WebSocket send failed: {exc!r}")
    except Exception:
        pass


@dataclass
class WebSocketConnection:
    """Represents a WebSocket connection with metadata."""
    websocket: WebSocket
    user_id: str
    connection_id: str
    connection_type: str  # 'research', 'writing', 'document'
    session_id: Optional[str] = None  # For writing sessions
    mission_ids: Set[str] = field(default_factory=set)  # For research missions
    connected_at: datetime = field(default_factory=datetime.now)
    last_ping: datetime = field(default_factory=datetime.now)  # Last message received from the client
    message_queue: Optional[asyncio.Queue] = None  # Outgoing messages, drained by sender_task
    sender_task: Optional[asyncio.Task] = None
    is_alive: bool = True


class WebSocketManager:
    """
    Singleton WebSocket manager for centralized connection handling.
    Each connection gets its own bounded queue and sender task, so one slow or
    dead client cannot delay delivery to the others.
    """
    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
            
        self._initialized = True
        self._connections: Dict[str, WebSocketConnection] = {}
        self._user_connections: Dict[str, Set[str]] = defaultdict(set)
        self._session_connections: Dict[str, Set[str]] = defaultdict(set)
        self._mission_subscriptions: Dict[str, Set[str]] = defaultdict(set)
        self._cleanup_task: Optional[asyncio.Task] = None
        self._lock = asyncio.Lock()
        # The event loop that owns all connections (set at startup or on first connect)
        self._loop: Optional[asyncio.AbstractEventLoop] = None

        logger.info("WebSocketManager initialized")

    def set_main_loop(self, loop: Optional[asyncio.AbstractEventLoop] = None):
        """Record the event loop that owns the WebSocket connections."""
        if loop is None:
            loop = asyncio.get_running_loop()
        self._loop = loop

    def _on_foreign_loop(self) -> bool:
        """True when called from a thread/loop other than the one owning the connections."""
        loop = self._loop
        if loop is None or loop.is_closed() or not loop.is_running():
            return False
        try:
            return asyncio.get_running_loop() is not loop
        except RuntimeError:
            return True

    def _handoff(self, coro) -> None:
        """Schedule a coroutine on the owning loop without waiting for it."""
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        future.add_done_callback(_log_future_exception)

    async def connect(
        self,
        websocket: WebSocket,
        user_id: str,
        connection_type: str,
        session_id: Optional[str] = None
    ) -> str:
        """
        Register a new WebSocket connection.
        Returns the connection ID.
        """
        if self._loop is None:
            self._loop = asyncio.get_running_loop()
        async with self._lock:
            # Check for existing connections and close duplicates
            if session_id and connection_type == 'writing':
                # For writing sessions, close any existing connections for the same session
                existing = [
                    conn_id for conn_id in self._session_connections.get(session_id, set())
                    if conn_id in self._connections
                ]
                for conn_id in existing:
                    logger.info(f"Closing duplicate writing connection {conn_id} for session {session_id}")
                    await self._close_connection(conn_id)
            
            # Create new connection
            connection_id = str(uuid.uuid4())
            connection = WebSocketConnection(
                websocket=websocket,
                user_id=user_id,
                connection_id=connection_id,
                connection_type=connection_type,
                session_id=session_id,
                message_queue=asyncio.Queue(maxsize=CONNECTION_QUEUE_SIZE)
            )
            connection.sender_task = asyncio.create_task(self._connection_sender(connection))

            # Store connection
            self._connections[connection_id] = connection
            self._user_connections[user_id].add(connection_id)

            if session_id:
                self._session_connections[session_id].add(connection_id)

            # Start background tasks if not running
            if self._cleanup_task is None or self._cleanup_task.done():
                self._cleanup_task = asyncio.create_task(self._cleanup_stale_connections())

            logger.info(f"WebSocket connected: {connection_id} (user: {user_id}, type: {connection_type})")
            return connection_id

    async def disconnect(self, connection_id: str):
        """Remove a WebSocket connection."""
        async with self._lock:
            await self._close_connection(connection_id)

    async def _close_connection(self, connection_id: str):
        """Internal method to close and cleanup a connection."""
        if connection_id not in self._connections:
            return
            
        connection = self._connections[connection_id]
        connection.is_alive = False
        
        # Remove from all registries
        self._user_connections[connection.user_id].discard(connection_id)
        
        if connection.session_id:
            self._session_connections[connection.session_id].discard(connection_id)
        
        # Remove from mission subscriptions
        for mission_id in list(connection.mission_ids):
            self._mission_subscriptions[mission_id].discard(connection_id)
            if not self._mission_subscriptions[mission_id]:
                del self._mission_subscriptions[mission_id]
        if not self._user_connections[connection.user_id]:
            del self._user_connections[connection.user_id]
        if connection.session_id and not self._session_connections[connection.session_id]:
            del self._session_connections[connection.session_id]

        # Remove connection before awaiting anything so no new messages are queued for it
        del self._connections[connection_id]

        # Stop its sender (unless we are being called from that sender)
        if connection.sender_task and connection.sender_task is not asyncio.current_task():
            connection.sender_task.cancel()
        try:
            connection.message_queue.put_nowait(None)  # Wakes the sender if it is idle
        except Exception:
            pass

        # Close WebSocket if still open; never let a dead client hold the lock
        try:
            await _with_timeout(connection.websocket.close(), SEND_TIMEOUT_SECONDS)
        except Exception:
            pass

        logger.info(f"WebSocket disconnected: {connection_id}")

    async def subscribe_to_mission(self, connection_id: str, mission_id: str):
        """Subscribe a connection to mission updates."""
        async with self._lock:
            if connection_id in self._connections:
                self._connections[connection_id].mission_ids.add(mission_id)
                self._mission_subscriptions[mission_id].add(connection_id)
                logger.debug(f"Connection {connection_id} subscribed to mission {mission_id}")

    async def unsubscribe_from_mission(self, connection_id: str, mission_id: str):
        """Unsubscribe a connection from mission updates."""
        async with self._lock:
            if connection_id in self._connections:
                self._connections[connection_id].mission_ids.discard(mission_id)
                self._mission_subscriptions[mission_id].discard(connection_id)
                logger.debug(f"Connection {connection_id} unsubscribed from mission {mission_id}")

    async def send_to_user(self, user_id: str, message: Dict[str, Any]):
        """Send a message to all connections for a specific user."""
        if self._on_foreign_loop():
            self._handoff(self.send_to_user(user_id, message))
            return
        message_id = str(uuid.uuid4())
        message['_msg_id'] = message_id
        
        async with self._lock:
            connection_ids = list(self._user_connections.get(user_id, set()))
        
        if connection_ids:
            await self._queue_message(message, connection_ids)

    async def send_to_session(self, session_id: str, message: Dict[str, Any]):
        """Send a message to all connections for a specific session."""
        if self._on_foreign_loop():
            self._handoff(self.send_to_session(session_id, message))
            return
        message_id = str(uuid.uuid4())
        message['_msg_id'] = message_id
        
        async with self._lock:
            connection_ids = list(self._session_connections.get(session_id, set()))
        
        if connection_ids:
            await self._queue_message(message, connection_ids)

    async def send_to_mission(self, mission_id: str, message: Dict[str, Any]):
        """Send a message to all connections subscribed to a mission."""
        if self._on_foreign_loop():
            self._handoff(self.send_to_mission(mission_id, message))
            return
        message_id = str(uuid.uuid4())
        message['_msg_id'] = message_id
        message['mission_id'] = mission_id  # Ensure mission_id is in message

        message_type = message.get('type', 'unknown')
        logger.debug(f"WebSocketManager.send_to_mission called for mission {mission_id}, type: {message_type}")

        async with self._lock:
            connection_ids = list(self._mission_subscriptions.get(mission_id, set()))

        if connection_ids:
            logger.debug(f"Found {len(connection_ids)} subscribers for mission {mission_id}, queuing message type: {message_type}")
            await self._queue_message(message, connection_ids)
        else:
            logger.debug(f"No subscribers for mission {mission_id}, message type: {message_type} will not be sent")

    async def send_to_connection(self, connection_id: str, message: Dict[str, Any]):
        """Send a message to a specific connection."""
        if self._on_foreign_loop():
            self._handoff(self.send_to_connection(connection_id, message))
            return
        message_id = str(uuid.uuid4())
        message['_msg_id'] = message_id
        
        if connection_id in self._connections:
            await self._queue_message(message, [connection_id])

    async def broadcast(self, message: Dict[str, Any], connection_type: Optional[str] = None):
        """Broadcast a message to all connections or specific type."""
        if self._on_foreign_loop():
            self._handoff(self.broadcast(message, connection_type))
            return
        message_id = str(uuid.uuid4())
        message['_msg_id'] = message_id
        
        async with self._lock:
            if connection_type:
                connection_ids = [
                    cid for cid, conn in self._connections.items()
                    if conn.connection_type == connection_type
                ]
            else:
                connection_ids = list(self._connections.keys())
        
        if connection_ids:
            await self._queue_message(message, connection_ids)

    async def _queue_message(self, message: Dict[str, Any], connection_ids: List[str]):
        """Serialize a message once and enqueue it on each target connection's queue."""
        try:
            message_text = json.dumps(message)
        except (TypeError, ValueError) as e:
            logger.error(f"Dropping WebSocket message that is not JSON serializable: {e}")
            return
        
        for conn_id in connection_ids:
            connection = self._connections.get(conn_id)
            if connection is None or not connection.is_alive:
                continue
            self._enqueue(connection, message_text)

    def _enqueue(self, connection: WebSocketConnection, message_text: str):
        """Put a message on a connection's queue; a client that cannot keep up is dropped."""
        try:
            connection.message_queue.put_nowait(message_text)
        except asyncio.QueueFull:
            logger.warning(
                f"WebSocket {connection.connection_id} has {CONNECTION_QUEUE_SIZE} undelivered messages; "
                f"closing it (the client will reconnect and resync)"
            )
            connection.is_alive = False
            asyncio.create_task(self.disconnect(connection.connection_id))

    async def _connection_sender(self, connection: WebSocketConnection):
        """Per-connection task: deliver queued messages in order, with a send timeout."""
        try:
            while connection.is_alive:
                message_text = await connection.message_queue.get()
                if message_text is None or not connection.is_alive:
                    return
                try:
                    await _with_timeout(
                        connection.websocket.send_text(message_text),
                        SEND_TIMEOUT_SECONDS
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.info(f"Send to WebSocket {connection.connection_id} failed ({e!r}); disconnecting")
                    connection.is_alive = False
                    await self.disconnect(connection.connection_id)
                    return
        except asyncio.CancelledError:
            pass

    async def _cleanup_stale_connections(self):
        """Background task to cleanup stale connections and send heartbeats."""
        while True:
            try:
                await asyncio.sleep(30)  # Check every 30 seconds
                await self._cleanup_pass()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"Error in cleanup task: {e}")

    async def _cleanup_pass(self, now: Optional[datetime] = None):
        """One heartbeat/stale-connection pass."""
        current_time = now or datetime.now()
        stale_timeout = timedelta(minutes=5)
        heartbeat_timeout = timedelta(seconds=45)

        # Snapshot under the lock; never await network I/O while holding it
        async with self._lock:
            connections = list(self._connections.values())

        stale_connections = []
        heartbeat_text = json.dumps({
            "type": "heartbeat",
            "timestamp": current_time.isoformat()
        })
        for conn in connections:
            # last_ping only moves when the client talks to us (ping / heartbeat_ack)
            time_since_ping = current_time - conn.last_ping
            if not conn.is_alive or time_since_ping > stale_timeout:
                stale_connections.append(conn.connection_id)
            elif time_since_ping > heartbeat_timeout:
                # Goes through the connection's own queue/sender, so it is bounded by the send timeout
                self._enqueue(conn, heartbeat_text)

        for conn_id in stale_connections:
            logger.info(f"Cleaning up stale connection: {conn_id}")
            await self.disconnect(conn_id)

    async def handle_ping(self, connection_id: str):
        """Update last ping time for a connection."""
        if connection_id in self._connections:
            self._connections[connection_id].last_ping = datetime.now()

    def get_connection_info(self, connection_id: str) -> Optional[Dict[str, Any]]:
        """Get information about a specific connection."""
        if connection_id not in self._connections:
            return None
        
        conn = self._connections[connection_id]
        return {
            'connection_id': conn.connection_id,
            'user_id': conn.user_id,
            'connection_type': conn.connection_type,
            'session_id': conn.session_id,
            'mission_ids': list(conn.mission_ids),
            'connected_at': conn.connected_at.isoformat(),
            'last_ping': conn.last_ping.isoformat(),
            'is_alive': conn.is_alive
        }

    def get_stats(self) -> Dict[str, Any]:
        """Get statistics about current connections."""
        return {
            'total_connections': len(self._connections),
            'connections_by_type': {
                conn_type: sum(1 for c in self._connections.values() if c.connection_type == conn_type)
                for conn_type in ['research', 'writing', 'document']
            },
            'unique_users': len(self._user_connections),
            'active_sessions': len(self._session_connections),
            'active_missions': len(self._mission_subscriptions),
            'queued_messages': sum(
                c.message_queue.qsize() for c in self._connections.values() if c.message_queue is not None
            )
        }


# Global instance
websocket_manager = WebSocketManager()


def get_websocket_manager() -> WebSocketManager:
    """Return the global WebSocketManager instance."""
    return websocket_manager