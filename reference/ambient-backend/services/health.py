"""Connection health monitoring service for long-running recordings."""

import asyncio
import time
from enum import Enum
from typing import Any, Callable


# Health check configuration
HEALTH_CHECK_INTERVAL = 60.0  # seconds between health checks
HEALTH_CHECK_TIMEOUT = 10.0   # timeout for individual health check
SESSION_HEALTH_CHECK_INTERVAL = 120.0  # seconds between per-session checks


class HealthStatus(Enum):
    """Health status for monitored connections."""
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    UNKNOWN = "unknown"


class ConnectionHealth:
    """Health state for a single connection type."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.status = HealthStatus.UNKNOWN
        self.last_check: float | None = None
        self.last_success: float | None = None
        self.consecutive_failures = 0
        self.error_message: str | None = None

    def mark_healthy(self) -> None:
        """Mark connection as healthy."""
        self.status = HealthStatus.HEALTHY
        self.last_check = time.time()
        self.last_success = time.time()
        self.consecutive_failures = 0
        self.error_message = None

    def mark_unhealthy(self, error: str) -> None:
        """Mark connection as unhealthy."""
        self.consecutive_failures += 1
        self.last_check = time.time()
        self.error_message = error

        if self.consecutive_failures >= 3:
            self.status = HealthStatus.UNHEALTHY
        else:
            self.status = HealthStatus.DEGRADED

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for API response."""
        return {
            "name": self.name,
            "status": self.status.value,
            "last_check": self.last_check,
            "last_success": self.last_success,
            "consecutive_failures": self.consecutive_failures,
            "error_message": self.error_message,
        }


class ConnectionHealthMonitor:
    """Background health monitor for database connections.

    Monitors Supabase and Neo4j connections during long recording sessions.
    Attempts automatic reconnection on failure.
    """

    def __init__(self) -> None:
        self._supabase_health = ConnectionHealth("supabase")
        self._neo4j_health = ConnectionHealth("neo4j")
        self._is_running = False
        self._monitor_task: asyncio.Task | None = None
        self._supabase_check: Callable[[], Any] | None = None
        self._neo4j_check: Callable[[], Any] | None = None
        self._supabase_reconnect: Callable[[], Any] | None = None
        self._neo4j_reconnect: Callable[[], Any] | None = None

    def configure(
        self,
        supabase_check: Callable[[], Any],
        neo4j_check: Callable[[], Any],
        supabase_reconnect: Callable[[], Any] | None = None,
        neo4j_reconnect: Callable[[], Any] | None = None,
    ) -> None:
        """Configure health check callbacks.

        Args:
            supabase_check: Async function to verify Supabase connection
            neo4j_check: Async function to verify Neo4j connection
            supabase_reconnect: Async function to reconnect Supabase (optional)
            neo4j_reconnect: Async function to reconnect Neo4j (optional)
        """
        self._supabase_check = supabase_check
        self._neo4j_check = neo4j_check
        self._supabase_reconnect = supabase_reconnect
        self._neo4j_reconnect = neo4j_reconnect

    async def start(self) -> None:
        """Start the background health monitor."""
        if self._is_running:
            return

        self._is_running = True
        self._monitor_task = asyncio.create_task(self._monitor_loop())
        print("[Health] Background health monitor started", flush=True)

    async def stop(self) -> None:
        """Stop the background health monitor."""
        self._is_running = False
        if self._monitor_task and not self._monitor_task.done():
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except asyncio.CancelledError:
                pass
        print("[Health] Background health monitor stopped", flush=True)

    async def _monitor_loop(self) -> None:
        """Main monitoring loop."""
        while self._is_running:
            try:
                await asyncio.sleep(HEALTH_CHECK_INTERVAL)
                if not self._is_running:
                    break

                await self._check_supabase()
                await self._check_neo4j()

            except asyncio.CancelledError:
                break
            except Exception as e:
                print(f"[Health] Monitor loop error: {e}", flush=True)

    async def _check_supabase(self) -> None:
        """Check Supabase connection health."""
        if not self._supabase_check:
            return

        try:
            await asyncio.wait_for(
                self._supabase_check(),
                timeout=HEALTH_CHECK_TIMEOUT,
            )
            self._supabase_health.mark_healthy()
        except Exception as e:
            print(f"[Health] Supabase health check failed: {e}", flush=True)
            self._supabase_health.mark_unhealthy(str(e))

            # Attempt reconnection
            if self._supabase_reconnect and self._supabase_health.status == HealthStatus.UNHEALTHY:
                print("[Health] Attempting Supabase reconnection...", flush=True)
                try:
                    await self._supabase_reconnect()
                    print("[Health] Supabase reconnected", flush=True)
                except Exception as re:
                    print(f"[Health] Supabase reconnection failed: {re}", flush=True)

    async def _check_neo4j(self) -> None:
        """Check Neo4j connection health."""
        if not self._neo4j_check:
            return

        try:
            await asyncio.wait_for(
                self._neo4j_check(),
                timeout=HEALTH_CHECK_TIMEOUT,
            )
            self._neo4j_health.mark_healthy()
        except Exception as e:
            print(f"[Health] Neo4j health check failed: {e}", flush=True)
            self._neo4j_health.mark_unhealthy(str(e))

            # Attempt reconnection
            if self._neo4j_reconnect and self._neo4j_health.status == HealthStatus.UNHEALTHY:
                print("[Health] Attempting Neo4j reconnection...", flush=True)
                try:
                    await self._neo4j_reconnect()
                    print("[Health] Neo4j reconnected", flush=True)
                except Exception as re:
                    print(f"[Health] Neo4j reconnection failed: {re}", flush=True)

    def get_status(self) -> dict[str, Any]:
        """Get current health status for all connections."""
        overall = HealthStatus.HEALTHY

        if (self._supabase_health.status == HealthStatus.UNHEALTHY or
            self._neo4j_health.status == HealthStatus.UNHEALTHY):
            overall = HealthStatus.UNHEALTHY
        elif (self._supabase_health.status == HealthStatus.DEGRADED or
              self._neo4j_health.status == HealthStatus.DEGRADED):
            overall = HealthStatus.DEGRADED
        elif (self._supabase_health.status == HealthStatus.UNKNOWN or
              self._neo4j_health.status == HealthStatus.UNKNOWN):
            overall = HealthStatus.UNKNOWN

        return {
            "overall": overall.value,
            "connections": {
                "supabase": self._supabase_health.to_dict(),
                "neo4j": self._neo4j_health.to_dict(),
            },
            "monitoring_active": self._is_running,
        }

    async def check_now(self) -> dict[str, Any]:
        """Run health check immediately and return status."""
        await self._check_supabase()
        await self._check_neo4j()
        return self.get_status()

    @property
    def is_healthy(self) -> bool:
        """Check if all connections are healthy."""
        return (
            self._supabase_health.status in (HealthStatus.HEALTHY, HealthStatus.UNKNOWN) and
            self._neo4j_health.status in (HealthStatus.HEALTHY, HealthStatus.UNKNOWN)
        )


# Global health monitor instance
_health_monitor: ConnectionHealthMonitor | None = None


def get_health_monitor() -> ConnectionHealthMonitor:
    """Get the global health monitor instance."""
    global _health_monitor
    if _health_monitor is None:
        _health_monitor = ConnectionHealthMonitor()
    return _health_monitor


async def init_health_monitor(
    supabase_check: Callable[[], Any],
    neo4j_check: Callable[[], Any],
    supabase_reconnect: Callable[[], Any] | None = None,
    neo4j_reconnect: Callable[[], Any] | None = None,
) -> ConnectionHealthMonitor:
    """Initialize and start the global health monitor."""
    monitor = get_health_monitor()
    monitor.configure(
        supabase_check=supabase_check,
        neo4j_check=neo4j_check,
        supabase_reconnect=supabase_reconnect,
        neo4j_reconnect=neo4j_reconnect,
    )
    await monitor.start()
    return monitor


async def shutdown_health_monitor() -> None:
    """Stop the global health monitor."""
    global _health_monitor
    if _health_monitor:
        await _health_monitor.stop()
        _health_monitor = None
