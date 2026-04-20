# ---------------------------------------------------------------------------
# services/resilience.py — retry with backoff/jitter and circuit breaker
#
# Design goals:
#   - Centralized retry logic (not scattered across routes)
#   - Per-provider circuit breaker
#   - Exponential backoff with jitter
#   - Bounded concurrency via semaphore
#   - Configurable from settings
# ---------------------------------------------------------------------------
from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Coroutine, TypeVar

from app.core.logging import get_logger

_log = get_logger(__name__)

T = TypeVar("T")


# ─────────────────────────────────────── retry configuration ─────────────────

@dataclass
class RetryConfig:
    """Configuration for retry behavior."""
    max_attempts: int = 3
    base_delay_seconds: float = 1.0
    max_delay_seconds: float = 30.0
    jitter_factor: float = 0.1  # ±10% jitter
    exponential_base: float = 2.0
    
    # Which exceptions are retryable
    retryable_exceptions: tuple[type[Exception], ...] = (
        Exception,  # Override this for specific cases
    )


# ─────────────────────────────────────── retry logic ─────────────────────────

class RetryExhaustedError(Exception):
    """Raised when all retry attempts are exhausted."""
    
    def __init__(self, last_error: Exception, attempts: int) -> None:
        self.last_error = last_error
        self.attempts = attempts
        super().__init__(f"Retry exhausted after {attempts} attempts: {last_error}")


async def retry_with_backoff(
    operation: Callable[[], Coroutine[Any, Any, T]],
    config: RetryConfig,
    operation_name: str = "operation",
    context: dict[str, Any] | None = None,
) -> T:
    """Execute an operation with retry, exponential backoff, and jitter.
    
    Args:
        operation: The async operation to retry
        config: Retry configuration
        operation_name: Name for logging
        context: Additional context for logging
        
    Returns:
        The result of the operation
        
    Raises:
        RetryExhaustedError: If all attempts fail
    """
    context = context or {}
    last_error: Exception | None = None
    
    for attempt in range(1, config.max_attempts + 1):
        try:
            return await operation()
        except Exception as e:
            last_error = e
            
            # Check if this exception type is retryable
            if not isinstance(e, config.retryable_exceptions):
                _log.debug(
                    f"{operation_name}.non_retryable_error",
                    extra={**context, "error": str(e), "attempt": attempt},
                )
                raise
            
            if attempt >= config.max_attempts:
                break
            
            # Calculate delay with exponential backoff
            delay = min(
                config.base_delay_seconds * (config.exponential_base ** (attempt - 1)),
                config.max_delay_seconds,
            )
            
            # Add jitter (±jitter_factor)
            jitter = delay * config.jitter_factor * (2 * random.random() - 1)
            delay_with_jitter = delay + jitter
            
            _log.warning(
                f"{operation_name}.retry",
                extra={
                    **context,
                    "attempt": attempt,
                    "max_attempts": config.max_attempts,
                    "delay": round(delay_with_jitter, 3),
                    "error": str(e),
                },
            )
            
            await asyncio.sleep(delay_with_jitter)
    
    # All attempts exhausted
    raise RetryExhaustedError(last_error or Exception("Unknown error"), config.max_attempts)


# ─────────────────────────────────────── circuit breaker ─────────────────────

class CircuitState(Enum):
    """Circuit breaker states."""
    CLOSED = "closed"      # Normal operation, requests pass through
    OPEN = "open"          # Failure threshold reached, requests blocked
    HALF_OPEN = "half_open"  # Testing if service recovered


@dataclass
class CircuitBreakerConfig:
    """Configuration for circuit breaker."""
    failure_threshold: int = 5           # Failures to open circuit
    success_threshold: int = 2           # Successes to close from half-open
    open_duration_seconds: float = 30.0  # Time before attempting half-open
    half_open_max_calls: int = 3         # Max calls in half-open state


class CircuitBreaker:
    """Per-provider circuit breaker.
    
    Tracks failures and opens when threshold is reached, preventing
    cascading failures and giving providers time to recover.
    """
    
    def __init__(
        self,
        provider_id: str,
        config: CircuitBreakerConfig | None = None,
    ) -> None:
        self._provider_id = provider_id
        self._config = config or CircuitBreakerConfig()
        self._state = CircuitState.CLOSED
        
        # Failure tracking
        self._failure_count = 0
        self._success_count = 0
        self._last_failure_time: float | None = None
        
        # Half-open tracking
        self._half_open_calls = 0
        self._half_open_start: float | None = None
        
        # Statistics
        self._total_calls = 0
        self._total_failures = 0
        self._total_successes = 0
        self._blocked_calls = 0
    
    @property
    def state(self) -> CircuitState:
        """Get current circuit state."""
        self._transition_if_needed()
        return self._state
    
    @property
    def is_closed(self) -> bool:
        return self.state == CircuitState.CLOSED
    
    @property
    def is_open(self) -> bool:
        return self.state == CircuitState.OPEN
    
    @property
    def is_half_open(self) -> bool:
        return self.state == CircuitState.HALF_OPEN
    
    def can_execute(self) -> bool:
        """Check if a call should be allowed through."""
        self._transition_if_needed()
        
        if self._state == CircuitState.CLOSED:
            return True
        
        if self._state == CircuitState.OPEN:
            self._blocked_calls += 1
            _log.debug(
                "circuit.breaker.blocked",
                extra={"provider": self._provider_id, "state": self._state.value},
            )
            return False
        
        if self._state == CircuitState.HALF_OPEN:
            if self._half_open_calls < self._config.half_open_max_calls:
                return True
            self._blocked_calls += 1
            return False
        
        return True
    
    def record_success(self) -> None:
        """Record a successful call."""
        self._total_calls += 1
        self._total_successes += 1
        
        if self._state == CircuitState.HALF_OPEN:
            self._success_count += 1
            self._half_open_calls += 1
            
            if self._success_count >= self._config.success_threshold:
                _log.info(
                    "circuit.breaker.close",
                    extra={"provider": self._provider_id},
                )
                self._close()
        elif self._state == CircuitState.CLOSED:
            # Reset failure count on success in closed state
            if self._failure_count > 0:
                self._failure_count = 0
    
    def record_failure(self) -> None:
        """Record a failed call."""
        self._total_calls += 1
        self._total_failures += 1
        self._failure_count += 1
        self._last_failure_time = time.monotonic()
        
        if self._state == CircuitState.HALF_OPEN:
            self._half_open_calls += 1
            _log.warning(
                "circuit.breaker.open_from_half",
                extra={"provider": self._provider_id},
            )
            self._open()
        elif self._state == CircuitState.CLOSED:
            if self._failure_count >= self._config.failure_threshold:
                _log.warning(
                    "circuit.breaker.open",
                    extra={
                        "provider": self._provider_id,
                        "failures": self._failure_count,
                    },
                )
                self._open()
    
    def _transition_if_needed(self) -> None:
        """Check if we should transition from OPEN to HALF_OPEN."""
        if self._state != CircuitState.OPEN:
            return
        
        if self._last_failure_time is None:
            return
        
        elapsed = time.monotonic() - self._last_failure_time
        if elapsed >= self._config.open_duration_seconds:
            _log.info(
                "circuit.breaker.half_open",
                extra={"provider": self._provider_id, "elapsed_seconds": elapsed},
            )
            self._half_open()
    
    def _close(self) -> None:
        """Close the circuit (normal operation)."""
        self._state = CircuitState.CLOSED
        self._failure_count = 0
        self._success_count = 0
        self._half_open_calls = 0
        self._half_open_start = None
    
    def _open(self) -> None:
        """Open the circuit (block calls)."""
        self._state = CircuitState.OPEN
        self._success_count = 0
        self._half_open_calls = 0
        self._half_open_start = None
    
    def _half_open(self) -> None:
        """Enter half-open state (test if recovered)."""
        self._state = CircuitState.HALF_OPEN
        self._failure_count = 0
        self._success_count = 0
        self._half_open_calls = 0
        self._half_open_start = time.monotonic()
    
    def get_stats(self) -> dict[str, Any]:
        """Get circuit breaker statistics."""
        return {
            "provider_id": self._provider_id,
            "state": self._state.value,
            "failure_count": self._failure_count,
            "success_count": self._success_count,
            "total_calls": self._total_calls,
            "total_failures": self._total_failures,
            "total_successes": self._total_successes,
            "blocked_calls": self._blocked_calls,
            "config": {
                "failure_threshold": self._config.failure_threshold,
                "success_threshold": self._config.success_threshold,
                "open_duration_seconds": self._config.open_duration_seconds,
            },
        }


# ─────────────────────────────────────── circuit breaker registry ────────────

class CircuitBreakerRegistry:
    """Registry of circuit breakers per provider."""
    
    def __init__(self) -> None:
        self._breakers: dict[str, CircuitBreaker] = {}
        self._default_config = CircuitBreakerConfig()
    
    def get(self, provider_id: str) -> CircuitBreaker:
        """Get or create a circuit breaker for a provider."""
        if provider_id not in self._breakers:
            self._breakers[provider_id] = CircuitBreaker(
                provider_id=provider_id,
                config=self._default_config,
            )
        return self._breakers[provider_id]
    
    def set_config(self, config: CircuitBreakerConfig) -> None:
        """Set default config for new circuit breakers."""
        self._default_config = config
    
    def get_all_stats(self) -> dict[str, dict[str, Any]]:
        """Get stats for all circuit breakers."""
        return {pid: cb.get_stats() for pid, cb in self._breakers.items()}
    
    def reset(self, provider_id: str | None = None) -> None:
        """Reset a specific or all circuit breakers."""
        if provider_id:
            self._breakers.pop(provider_id, None)
        else:
            self._breakers.clear()


# ─────────────────────────────────────── bounded concurrency ─────────────────

@dataclass
class ConcurrencyLimiter:
    """Bounded concurrency limiter using semaphore."""
    
    max_concurrent: int = 10
    _semaphore: asyncio.Semaphore = field(init=False)
    
    def __post_init__(self) -> None:
        self._semaphore = asyncio.Semaphore(self.max_concurrent)
    
    async def acquire(self) -> asyncio.Semaphore:
        """Acquire the semaphore."""
        await self._semaphore.acquire()
        return self._semaphore
    
    def release(self) -> None:
        """Release the semaphore."""
        self._semaphore.release()
    
    @property
    def available(self) -> int:
        """Get number of available slots."""
        # Semaphore._value is the internal counter
        return self._semaphore._value  # type: ignore


# ─────────────────────────────────────── singleton pattern ─────────────────

_circuit_registry: CircuitBreakerRegistry | None = None
_concurrency_limiter: ConcurrencyLimiter | None = None


def get_circuit_breaker_registry() -> CircuitBreakerRegistry:
    """Get the global circuit breaker registry."""
    global _circuit_registry
    if _circuit_registry is None:
        _circuit_registry = CircuitBreakerRegistry()
    return _circuit_registry


def get_concurrency_limiter(max_concurrent: int = 10) -> ConcurrencyLimiter:
    """Get the global concurrency limiter."""
    global _concurrency_limiter
    if _concurrency_limiter is None:
        _concurrency_limiter = ConcurrencyLimiter(max_concurrent=max_concurrent)
    return _concurrency_limiter


def reset_resilience() -> None:
    """Reset all resilience components (useful for testing)."""
    global _circuit_registry, _concurrency_limiter
    _circuit_registry = None
    _concurrency_limiter = None
