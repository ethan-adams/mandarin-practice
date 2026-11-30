// The Mandarin backend: one Cloudflare Worker that serves the prebuilt audio
// clips from R2 (/v1/audio/*) and a read-only Character GraphQL API (/graphql).
// Both are public, read-only data and no cookies are ever used, so CORS is open.
//
// The old encrypted progress sync route (/v1/blob/*) is retired: accounts and
// progress live in mandarin-api now, and the route let anyone write or delete
// blobs without auth. Its KV data is left in place until the namespace is
// deleted by hand.

import { handleAudio, type AudioBucket } from './audio';
import { handleGraphQL } from './graphql';

export interface Env {
  /** R2 bucket binding for prebuilt audio clips. */
  MANDARIN_AUDIO: AudioBucket;
  /** Optional CORS allow-list origin; defaults to '*'. */
  ALLOW_ORIGIN?: string;
}

function corsHeaders(env: Env): Record<string, string> {
  return {
    'access-control-allow-origin': env.ALLOW_ORIGIN || '*',
    'access-control-allow-methods': 'GET, HEAD, POST, OPTIONS',
    'access-control-allow-headers': 'content-type',
    'access-control-max-age': '86400',
  };
}

function withHeaders(response: Response, env: Env): Response {
  const headers = new Headers(response.headers);
  for (const [k, v] of Object.entries(corsHeaders(env))) headers.set(k, v);
  headers.set('x-content-type-options', 'nosniff');
  return new Response(response.body, { status: response.status, statusText: response.statusText, headers });
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    if (request.method === 'OPTIONS') {
      return new Response(null, { status: 204, headers: corsHeaders(env) });
    }

    const { pathname } = new URL(request.url);

    if (pathname === '/' || pathname === '/health') {
      return withHeaders(new Response('mandarin-backend: ok', { status: 200 }), env);
    }

    if (pathname === '/graphql') {
      return withHeaders(await handleGraphQL(request), env);
    }

    const audioResponse = await handleAudio(request, env.MANDARIN_AUDIO);
    if (audioResponse) return withHeaders(audioResponse, env);

    return withHeaders(new Response(JSON.stringify({ error: 'not found' }), {
      status: 404,
      headers: { 'content-type': 'application/json; charset=utf-8' },
    }), env);
  },
};
