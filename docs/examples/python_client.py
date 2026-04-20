#!/usr/bin/env python3
"""
web-search-service Python Client Example

Minimal example showing how to call the web-search-service API.
This is NOT a reusable SDK - just copy-paste what you need.

Requirements:
    pip install httpx

Usage:
    export WEB_SEARCH_URL="http://localhost:8080"
    python python_client.py
"""
from __future__ import annotations

import os
import httpx

# Configuration
BASE_URL = os.getenv("WEB_SEARCH_URL", "http://localhost:8080")


def search_web(query: str, max_results: int = 10) -> dict:
    """Search the web."""
    response = httpx.post(
        f"{BASE_URL}/v1/search/web",
        json={
            "query": query,
            "max_results": max_results,
            "language": "en",
        },
        timeout=30.0,
    )
    response.raise_for_status()
    return response.json()


def search_news(query: str, max_results: int = 10, time_range: str = "week") -> dict:
    """Search for news articles."""
    response = httpx.post(
        f"{BASE_URL}/v1/search/news",
        json={
            "query": query,
            "max_results": max_results,
            "time_range": time_range,  # "day", "week", "month", "year"
            "language": "en",
        },
        timeout=30.0,
    )
    response.raise_for_status()
    return response.json()


def search_images(query: str, max_results: int = 10) -> dict:
    """Search for images."""
    response = httpx.post(
        f"{BASE_URL}/v1/search/images",
        json={
            "query": query,
            "max_results": max_results,
            "safe_search": "moderate",  # "off", "moderate", "strict"
        },
        timeout=30.0,
    )
    response.raise_for_status()
    return response.json()


def fetch_url(url: str, extract_mode: str = "main_text") -> dict:
    """Fetch and extract content from a URL."""
    response = httpx.post(
        f"{BASE_URL}/v1/fetch",
        json={
            "url": url,
            "extract_mode": extract_mode,  # "main_text", "metadata_only", "raw_html"
            "include_metadata": True,
            "timeout_ms": 15000,
        },
        timeout=30.0,
    )
    response.raise_for_status()
    return response.json()


def main():
    """Run example calls."""
    print("=" * 60)
    print("Web Search Service - Python Client Examples")
    print(f"Base URL: {BASE_URL}")
    print("=" * 60)

    # Web search
    print("\n1. Web Search: 'Python programming'")
    print("-" * 40)
    try:
        result = search_web("Python programming", max_results=3)
        print(f"Request ID: {result.get('request_id')}")
        print(f"Provider: {result.get('provider_used')}")
        print(f"Results: {len(result.get('data', []))}")
        for item in result.get("data", [])[:2]:
            print(f"  - {item.get('title')[:50]}... ({item.get('url')})")
    except Exception as e:
        print(f"Error: {e}")

    # News search
    print("\n2. News Search: 'artificial intelligence'")
    print("-" * 40)
    try:
        result = search_news("artificial intelligence", max_results=3, time_range="week")
        print(f"Request ID: {result.get('request_id')}")
        print(f"Results: {len(result.get('data', []))}")
        for item in result.get("data", [])[:2]:
            print(f"  - {item.get('title')[:50]}... ({item.get('source')})")
    except Exception as e:
        print(f"Error: {e}")

    # Image search
    print("\n3. Image Search: 'mountain landscape'")
    print("-" * 40)
    try:
        result = search_images("mountain landscape", max_results=3)
        print(f"Request ID: {result.get('request_id')}")
        print(f"Results: {len(result.get('data', []))}")
        for item in result.get("data", [])[:2]:
            print(f"  - {item.get('title')[:50]}... ({item.get('image_url', 'N/A')[:60]})")
    except Exception as e:
        print(f"Error: {e}")

    # Fetch URL
    print("\n4. Fetch URL: 'https://en.wikipedia.org/wiki/Python_(programming_language)'")
    print("-" * 40)
    try:
        result = fetch_url("https://en.wikipedia.org/wiki/Python_(programming_language)")
        print(f"Request ID: {result.get('request_id')}")
        data = result.get("data", {})
        print(f"Title: {data.get('title')}")
        print(f"Word count: {data.get('word_count')}")
        print(f"Text preview: {data.get('text', '')[:200]}...")
    except Exception as e:
        print(f"Error: {e}")

    print("\n" + "=" * 60)
    print("Examples complete!")
    print("=" * 60)


if __name__ == "__main__":
    main()
