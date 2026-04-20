# ---------------------------------------------------------------------------
# tests/unit/test_circuit_breaker.py — circuit breaker open/close behavior tests
# ---------------------------------------------------------------------------
from __future__ import annotations

import time

import pytest

from app.services.resilience import (
    CircuitBreaker,
    CircuitBreakerConfig,
    CircuitBreakerRegistry,
    CircuitState,
)


class TestCircuitBreakerStates:
    def test_initial_state_is_closed(self):
        cb = CircuitBreaker("test_provider")
        assert cb.state == CircuitState.CLOSED
        assert cb.is_closed
        assert not cb.is_open
        assert not cb.is_half_open

    def test_open_transitions_to_half_open_after_duration(self):
        config = CircuitBreakerConfig(
            failure_threshold=1,
            open_duration_seconds=0.01,  # Very short for testing
        )
        cb = CircuitBreaker("test_provider", config=config)
        
        # Trigger open
        cb.record_failure()
        assert cb.is_open
        
        # Wait for transition
        time.sleep(0.02)
        
        # Should now be half_open
        assert cb.can_execute()  # This triggers transition check
        assert cb.is_half_open

    def test_closed_allows_execution(self):
        cb = CircuitBreaker("test_provider")
        assert cb.can_execute()

    def test_open_blocks_execution(self):
        config = CircuitBreakerConfig(failure_threshold=1)
        cb = CircuitBreaker("test_provider", config=config)
        
        cb.record_failure()
        assert cb.is_open
        assert not cb.can_execute()

    def test_half_open_allows_limited_execution(self):
        config = CircuitBreakerConfig(
            failure_threshold=1,
            open_duration_seconds=0.01,
            half_open_max_calls=2,
        )
        cb = CircuitBreaker("test_provider", config=config)
        
        # Open then transition to half_open
        cb.record_failure()
        time.sleep(0.02)
        cb.can_execute()  # Trigger transition
        
        assert cb.is_half_open
        
        # First call allowed and completes successfully
        assert cb.can_execute()
        cb.record_success()
        
        # Second call allowed and completes successfully
        assert cb.can_execute()
        cb.record_success()
        
        # After 2 successful calls, circuit should close
        assert cb.is_closed
        
        # Now can_execute should return True (circuit is closed)
        assert cb.can_execute()


class TestCircuitBreakerTransitions:
    def test_failure_in_closed_counts_toward_threshold(self):
        config = CircuitBreakerConfig(failure_threshold=3)
        cb = CircuitBreaker("test_provider", config=config)
        
        cb.record_failure()
        assert cb.is_closed  # Not yet open
        
        cb.record_failure()
        assert cb.is_closed  # Still not open
        
        cb.record_failure()
        assert cb.is_open  # Now open

    def test_success_resets_failure_count_in_closed(self):
        config = CircuitBreakerConfig(failure_threshold=3)
        cb = CircuitBreaker("test_provider", config=config)
        
        cb.record_failure()
        cb.record_failure()
        assert cb._failure_count == 2
        
        cb.record_success()
        # Failure count should be reset
        assert cb._failure_count == 0
        assert cb.is_closed

    def test_success_in_half_open_counts_toward_closing(self):
        config = CircuitBreakerConfig(
            failure_threshold=1,
            success_threshold=2,
            open_duration_seconds=0.01,
        )
        cb = CircuitBreaker("test_provider", config=config)
        
        # Open then transition to half_open
        cb.record_failure()
        time.sleep(0.02)
        cb.can_execute()
        assert cb.is_half_open
        
        # First success
        cb.record_success()
        assert cb.is_half_open  # Still half_open
        
        # Second success - should close
        cb.record_success()
        assert cb.is_closed

    def test_failure_in_half_open_reopens(self):
        config = CircuitBreakerConfig(
            failure_threshold=1,
            open_duration_seconds=0.01,
        )
        cb = CircuitBreaker("test_provider", config=config)
        
        # Open then transition to half_open
        cb.record_failure()
        time.sleep(0.02)
        cb.can_execute()
        assert cb.is_half_open
        
        # Failure should reopen
        cb.record_failure()
        assert cb.is_open


class TestCircuitBreakerStats:
    def test_stats_tracked(self):
        cb = CircuitBreaker("test_provider")
        
        cb.record_success()
        cb.record_success()
        cb.record_failure()
        
        stats = cb.get_stats()
        assert stats["provider_id"] == "test_provider"
        assert stats["total_calls"] == 3
        assert stats["total_successes"] == 2
        assert stats["total_failures"] == 1

    def test_blocked_calls_tracked(self):
        config = CircuitBreakerConfig(failure_threshold=1)
        cb = CircuitBreaker("test_provider", config=config)
        
        cb.record_failure()  # Opens circuit
        cb.can_execute()  # Should be blocked
        
        stats = cb.get_stats()
        assert stats["blocked_calls"] == 1

    def test_config_included_in_stats(self):
        config = CircuitBreakerConfig(
            failure_threshold=5,
            success_threshold=3,
            open_duration_seconds=30.0,
        )
        cb = CircuitBreaker("test_provider", config=config)
        
        stats = cb.get_stats()
        assert stats["config"]["failure_threshold"] == 5
        assert stats["config"]["success_threshold"] == 3
        assert stats["config"]["open_duration_seconds"] == 30.0


class TestCircuitBreakerRegistry:
    def test_get_creates_new_breaker(self):
        registry = CircuitBreakerRegistry()
        cb = registry.get("provider1")
        
        assert isinstance(cb, CircuitBreaker)
        assert cb._provider_id == "provider1"

    def test_get_returns_same_breaker(self):
        registry = CircuitBreakerRegistry()
        cb1 = registry.get("provider1")
        cb2 = registry.get("provider1")
        
        assert cb1 is cb2

    def test_different_providers_get_different_breakers(self):
        registry = CircuitBreakerRegistry()
        cb1 = registry.get("provider1")
        cb2 = registry.get("provider2")
        
        assert cb1 is not cb2
        assert cb1._provider_id == "provider1"
        assert cb2._provider_id == "provider2"

    def test_set_config_applies_to_new_breakers(self):
        registry = CircuitBreakerRegistry()
        registry.set_config(CircuitBreakerConfig(failure_threshold=10))
        
        cb = registry.get("provider1")
        assert cb._config.failure_threshold == 10

    def test_get_all_stats_returns_all_breakers(self):
        registry = CircuitBreakerRegistry()
        registry.get("provider1").record_success()
        registry.get("provider2").record_failure()
        
        all_stats = registry.get_all_stats()
        assert "provider1" in all_stats
        assert "provider2" in all_stats
        assert all_stats["provider1"]["total_successes"] == 1
        assert all_stats["provider2"]["total_failures"] == 1

    def test_reset_single_provider(self):
        registry = CircuitBreakerRegistry()
        cb1 = registry.get("provider1")
        cb1.record_failure()
        
        registry.reset("provider1")
        
        # Should get a fresh breaker
        cb1_new = registry.get("provider1")
        assert cb1_new is not cb1
        assert cb1_new._total_calls == 0

    def test_reset_all_providers(self):
        registry = CircuitBreakerRegistry()
        registry.get("provider1").record_success()
        registry.get("provider2").record_failure()
        
        registry.reset()
        
        # All should be fresh
        assert registry.get("provider1")._total_calls == 0
        assert registry.get("provider2")._total_calls == 0


class TestCircuitBreakerIntegration:
    def test_full_lifecycle(self):
        """Test a complete lifecycle: closed -> open -> half_open -> closed."""
        config = CircuitBreakerConfig(
            failure_threshold=2,
            success_threshold=2,
            open_duration_seconds=0.01,
        )
        cb = CircuitBreaker("test_provider", config=config)
        
        # Start closed
        assert cb.is_closed
        
        # Fail twice -> open
        cb.record_failure()
        cb.record_failure()
        assert cb.is_open
        
        # Can't execute when open
        assert not cb.can_execute()
        
        # Wait and transition to half_open
        time.sleep(0.02)
        assert cb.can_execute()  # Triggers transition
        assert cb.is_half_open
        
        # Succeed twice -> closed
        cb.record_success()
        cb.record_success()
        assert cb.is_closed
        
        # Can execute when closed
        assert cb.can_execute()

    def test_half_open_failure_reopens(self):
        """Test: half_open -> failure -> open."""
        config = CircuitBreakerConfig(
            failure_threshold=1,
            open_duration_seconds=0.01,
        )
        cb = CircuitBreaker("test_provider", config=config)
        
        # Open the circuit
        cb.record_failure()
        assert cb.is_open
        
        # Wait and go to half_open
        time.sleep(0.02)
        cb.can_execute()
        assert cb.is_half_open
        
        # Fail again
        cb.record_failure()
        assert cb.is_open
        
        # Still can't execute
        assert not cb.can_execute()
