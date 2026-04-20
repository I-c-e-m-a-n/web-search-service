/**
 * web-search-service TypeScript Client Example
 *
 * Minimal example showing how to call the web-search-service API.
 * This is NOT a reusable SDK - just copy-paste what you need.
 *
 * Requirements:
 *   npm install
 *
 * Usage:
 *   export WEB_SEARCH_URL="http://localhost:8080"
 *   npx tsx typescript_client.ts
 *   # or: npx ts-node typescript_client.ts
 */

const BASE_URL = process.env.WEB_SEARCH_URL || "http://localhost:8080";

interface SearchRequest {
  query: string;
  max_results?: number;
  language?: string;
  safe_search?: "off" | "moderate" | "strict";
  time_range?: "day" | "week" | "month" | "year";
  blocked_domains?: string[];
  domain_allowlist?: string[];
}

interface FetchRequest {
  url: string;
  extract_mode?: "main_text" | "metadata_only" | "raw_html";
  include_metadata?: boolean;
  include_html?: boolean;
  timeout_ms?: number;
  language?: string;
}

interface SearchEnvelope<T> {
  request_id: string;
  provider_used: string;
  took_ms: number;
  meta: {
    query: string;
    total_results: number;
    providers_queried: string[];
    providers_succeeded: string[];
  };
  data: T[];
  errors: unknown[];
}

interface NormalizedResult {
  rank: number;
  title: string;
  url: string;
  display_url: string;
  snippet: string;
  source: string;
  published_at?: string;
  thumbnail_url?: string;
}

interface ImageResult extends NormalizedResult {
  image_url: string;
  width?: number;
  height?: number;
}

interface FetchResult {
  url: string;
  requested_url: string;
  status_code: number;
  content_type: string;
  title?: string;
  text?: string;
  word_count?: number;
  html?: string;
  metadata: {
    title?: string;
    description?: string;
    author?: string;
    image?: string;
  };
  extractor_used: string;
}

async function searchWeb(query: string, maxResults: number = 10): Promise<SearchEnvelope<NormalizedResult>> {
  const response = await fetch(`${BASE_URL}/v1/search/web`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      query,
      max_results: maxResults,
      language: "en",
    }),
  });
  if (!response.ok) {
    throw new Error(`HTTP error! status: ${response.status}`);
  }
  return response.json();
}

async function searchNews(query: string, maxResults: number = 10, timeRange: string = "week"): Promise<SearchEnvelope<NormalizedResult>> {
  const response = await fetch(`${BASE_URL}/v1/search/news`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      query,
      max_results: maxResults,
      time_range: timeRange,
      language: "en",
    }),
  });
  if (!response.ok) {
    throw new Error(`HTTP error! status: ${response.status}`);
  }
  return response.json();
}

async function searchImages(query: string, maxResults: number = 10): Promise<SearchEnvelope<ImageResult>> {
  const response = await fetch(`${BASE_URL}/v1/search/images`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      query,
      max_results: maxResults,
      safe_search: "moderate",
    }),
  });
  if (!response.ok) {
    throw new Error(`HTTP error! status: ${response.status}`);
  }
  return response.json();
}

async function fetchUrl(url: string, extractMode: string = "main_text"): Promise<SearchEnvelope<FetchResult>> {
  const response = await fetch(`${BASE_URL}/v1/fetch`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      url,
      extract_mode: extractMode,
      include_metadata: true,
      timeout_ms: 15000,
    }),
  });
  if (!response.ok) {
    throw new Error(`HTTP error! status: ${response.status}`);
  }
  return response.json();
}

async function main(): Promise<void> {
  console.log("=".repeat(60));
  console.log("Web Search Service - TypeScript Client Examples");
  console.log(`Base URL: ${BASE_URL}`);
  console.log("=".repeat(60));

  // Web search
  console.log("\n1. Web Search: 'TypeScript programming'");
  console.log("-".repeat(40));
  try {
    const result = await searchWeb("TypeScript programming", 3);
    console.log(`Request ID: ${result.request_id}`);
    console.log(`Provider: ${result.provider_used}`);
    console.log(`Results: ${result.data.length}`);
    for (const item of result.data.slice(0, 2)) {
      console.log(`  - ${item.title.substring(0, 50)}... (${item.url})`);
    }
  } catch (error) {
    console.error(`Error: ${error}`);
  }

  // News search
  console.log("\n2. News Search: 'machine learning'");
  console.log("-".repeat(40));
  try {
    const result = await searchNews("machine learning", 3, "week");
    console.log(`Request ID: ${result.request_id}`);
    console.log(`Results: ${result.data.length}`);
    for (const item of result.data.slice(0, 2)) {
      console.log(`  - ${item.title.substring(0, 50)}... (${item.source})`);
    }
  } catch (error) {
    console.error(`Error: ${error}`);
  }

  // Image search
  console.log("\n3. Image Search: 'sunset ocean'");
  console.log("-".repeat(40));
  try {
    const result = await searchImages("sunset ocean", 3);
    console.log(`Request ID: ${result.request_id}`);
    console.log(`Results: ${result.data.length}`);
    for (const item of result.data.slice(0, 2)) {
      console.log(`  - ${item.title?.substring(0, 50) || "N/A"}... (${item.image_url?.substring(0, 60) || "N/A"})`);
    }
  } catch (error) {
    console.error(`Error: ${error}`);
  }

  // Fetch URL
  console.log("\n4. Fetch URL: 'https://en.wikipedia.org/wiki/TypeScript'");
  console.log("-".repeat(40));
  try {
    const result = await fetchUrl("https://en.wikipedia.org/wiki/TypeScript");
    console.log(`Request ID: ${result.request_id}`);
    const data = result.data;
    console.log(`Title: ${data.title}`);
    console.log(`Word count: ${data.word_count}`);
    console.log(`Text preview: ${data.text?.substring(0, 200) || "N/A"}...`);
  } catch (error) {
    console.error(`Error: ${error}`);
  }

  console.log("\n" + "=".repeat(60));
  console.log("Examples complete!");
  console.log("=".repeat(60));
}

main();
