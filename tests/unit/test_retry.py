# ---------------------------------------------------------------------------
# tests/unit/test_retry.py — retry behavior tests
# ---------------------------------------------------------------------------
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, call

import pytest

from app.services.resilience import (
    RetryConfig,
    RetryExhaustedError,
    retry_with_backoff,
)


class TestRetryWithBackoff:
    async def test_success_on_first_attempt(self):
        """Should return immediately on success."""
        operation = AsyncMock(return_value="success")
        config = RetryConfig(max_attempts=3, base_delay_seconds=0.01)
        
        result = await retry_with_backoff(
            operation,
            config=config,
            operation_name="test_op",
        )
        
        assert result == "success"
        assert operation.call_count == 1

    async def test_retry_on_failure_then_success(self):
        """Should retry and eventually succeed."""
        operation = AsyncMock(side_effect=[Exception("fail1"), Exception("fail2"), "success"])
        config = RetryConfig(max_attempts=3, base_delay_seconds=0.01)
        
        result = await retry_with_backoff(
            operation,
            config=config,
            operation_name="test_op",
        )
        
        assert result == "success"
        assert operation.call_count == 3

    async def test_exhaust_all_attempts_then_raise(self):
        """Should raise RetryExhaustedError after all attempts fail."""
        operation = AsyncMock(side_effect=Exception("always fails"))
        config = RetryConfig(max_attempts=3, base_delay_seconds=0.01)
        
        with pytest.raises(RetryExhaustedError) as exc_info:
            await retry_with_backoff(
                operation,
                config=config,
                operation_name="test_op",
            )
        
        assert exc_info.value.attempts == 3
        assert "always fails" in str(exc_info.value.last_error)
        assert operation.call_count == 3

    async def test_non_retryable_exception_not_retried(self):
        """Should not retry non-retryable exceptions."""
        
        class CustomError(Exception):
            pass
        
        operation = AsyncMock(side_effect=CustomError("not retryable"))
        config = RetryConfig(
            max_attempts=3,
            base_delay_seconds=0.01,
            retryable_exceptions=(ValueError,),  # CustomError not in list
        )
        
        with pytest.raises(CustomError):
            await retry_with_backoff(
                operation,
                config=config,
                operation_name="test_op",
            )
        
        # Should not retry
        assert operation.call_count == 1

    async def test_retryable_exception_is_retried(self):
        """Should retry specified exception types."""
        
        class CustomError(Exception):
            pass
        
        operation = AsyncMock(side_effect=[CustomError("retryable"), "success"])
        config = RetryConfig(
            max_attempts=3,
            base_delay_seconds=0.01,
            retryable_exceptions=(CustomError,),
        )
        
        result = await retry_with_backoff(
            operation,
            config=config,
            operation_name="test_op",
        )
        
        assert result == "success"
        assert operation.call_count == 2

    async def test_increasing_delays_with_backoff(self):
        """Should increase delay between retries."""
        delays = []
        
        async def mock_operation():
            raise Exception("fail")
        
        async def mock_sleep(delay):
            delays.append(delay)
        
        config = RetryConfig(
            max_attempts=4,
            base_delay_seconds=1.0,
            exponential_base=2.0,
        )
        
        # Patch asyncio.sleep to capture delays
        original_sleep = asyncio.sleep
        asyncio.sleep = mock_sleep
        
        try:
            with pytest.raises(RetryExhaustedError):
                await retry_with_backoff(
                    mock_operation,
                    config=config,
                    operation_name="test_op",
                )
        finally:
            asyncio.sleep = original_sleep
        
        # Should have 3 delays (after attempts 1, 2, 3)
        assert len(delays) == 3
        # Delays should increase: ~1s, ~2s, ~4s (with jitter)
        assert delays[0] < delays[1] < delays[2]
        # First delay should be around 1s ± jitter
        assert 0.8 < delays[0] < 1.2

    async def test_max_delay_capped(self):
        """Should not exceed max_delay_seconds."""
        delays = []
        
        async def mock_operation():
            raise Exception("fail")
        
        async def mock_sleep(delay):
            delays.append(delay)
        
        config = RetryConfig(
            max_attempts=10,
            base_delay_seconds=1.0,
            max_delay_seconds=5.0,
            exponential_base=2.0,
        )
        
        original_sleep = asyncio.sleep
        asyncio.sleep = mock_sleep
        
        try:
            with pytest.raises(RetryExhaustedError):
                await retry_with_backoff(
                    mock_operation,
                    config=config,
                    operation_name="test_op",
                )
        finally:
            asyncio.sleep = original_sleep
        
        # All delays should be <= max_delay_seconds (± jitter)
        for delay in delays:
            assert delay <= 5.5  # Allow some jitter margin

    async def test_context_passed_to_operation(self):
        """Should include context in logs (we verify operation is called correctly)."""
        operation = AsyncMock(return_value="success")
        config = RetryConfig(max_attempts=3)
        context = {"request_id": "abc123", "provider": "ddg"}
        
        await retry_with_backoff(
            operation,
            config=config,
            operation_name="test_op",
            context=context,
        )
        
        assert operation.called


class TestRetryConfig:
    def test_default_values(self):
        config = RetryConfig()
        assert config.max_attempts == 3
        assert config.base_delay_seconds == 1.0
        assert config.max_delay_seconds == 30.0
        assert config.jitter_factor == 0.1
        assert config.exponential_base == 2.0

    def test_custom_values(self):
        config = RetryConfig(
            max_attempts=5,
            base_delay_seconds=2.0,
            max_delay_seconds=60.0,
        )
        assert config.max_attempts == 5
        assert config.base_delay_seconds == 2.0
        assert config.max_delay_seconds == 60.0

    def test_retryable_exceptions_tuple(self):
        config = RetryConfig(retryable_exceptions=(ValueError, TypeError))
        assert ValueError in config.retryable_exceptions
        assert TypeError in config.retryable_exceptions


class TestRetryExhaustedError:
    def test_error_message_contains_attempts(self):
        original_error = Exception("connection refused")
        error = RetryExhaustedError(original_error, attempts=3)
        
        assert "3 attempts" in str(error)
        assert "connection refused" in str(error)
        assert error.attempts == 3
        assert error.last_error is original_error
