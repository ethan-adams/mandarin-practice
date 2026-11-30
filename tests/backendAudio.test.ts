import { describe, expect, it } from 'vitest';
import { handleAudio, type AudioBucket } from '../backend/src/audio';

const KEY = 'clips/v1/310330e62204c4917ec6de7df02d90e8.mp3';

function fakeBucket(keys: string[]): AudioBucket & { asked: string[] } {
  const asked: string[] = [];
  return {
    asked,
    async get(key) {
      asked.push(key);
      if (!keys.includes(key)) return null;
      return {
        body: null,
        httpEtag: '"etag"',
        writeHttpMetadata: (h: Headers) => h.set('content-type', 'audio/mpeg'),
      };
    },
  };
}

const get = (path: string, method = 'GET') => new Request(`https://w.example${path}`, { method });

describe('backend audio handler', () => {
  it('serves a content-addressed clip with an immutable cache header', async () => {
    const res = await handleAudio(get(`/v1/audio/${KEY}`), fakeBucket([KEY]));
    expect(res?.status).toBe(200);
    expect(res?.headers.get('cache-control')).toContain('immutable');
  });

  it('404s a well-formed key that is not in the bucket', async () => {
    const res = await handleAudio(get('/v1/audio/clips/v1/0000000000000000.mp3'), fakeBucket([]));
    expect(res?.status).toBe(404);
  });

  it('rejects traversal, listing-style, and non-clip keys without touching the bucket', async () => {
    const bucket = fakeBucket([KEY]);
    for (const path of [
      '/v1/audio/',
      '/v1/audio/clips/',
      '/v1/audio/clips/v1/',
      '/v1/audio/..%2F..%2Fsecret',
      '/v1/audio/clips/v1/..%2Fother.mp3',
      '/v1/audio/notes.txt',
      '/v1/audio/clips/v1/ABC.mp3',
      '/v1/audio/%E0%A4%A',
    ]) {
      const res = await handleAudio(get(path), bucket);
      expect(res?.status, path).toBe(400);
    }
    expect(bucket.asked).toEqual([]);
  });

  it('allows only GET and HEAD', async () => {
    const res = await handleAudio(get(`/v1/audio/${KEY}`, 'PUT'), fakeBucket([KEY]));
    expect(res?.status).toBe(405);
    const head = await handleAudio(get(`/v1/audio/${KEY}`, 'HEAD'), fakeBucket([KEY]));
    expect(head?.status).toBe(200);
    expect(head?.body).toBeNull();
  });

  it('returns null for other paths so the next handler can run', async () => {
    expect(await handleAudio(get('/graphql'), fakeBucket([]))).toBeNull();
  });
});
