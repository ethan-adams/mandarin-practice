import { describe, expect, it } from 'vitest';
import { handleGraphQL, MAX_BODY_BYTES, MAX_QUERY_CHARS } from '../backend/src/graphql';

const post = (query: string, variables?: Record<string, unknown>) =>
  new Request('https://api.test/graphql', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ query, variables }),
  });

describe('Character subgraph', () => {
  it('reports course stats derived from the HSK corpus', async () => {
    const res = await handleGraphQL(post('{ course { characterCount lessonCount hskLevels } }'));
    const { data } = await res.json();
    expect(data.course.characterCount).toBeGreaterThan(2000);
    expect(data.course.hskLevels).toEqual([1, 2, 3]);
  });

  it('resolves a single character by its hanzi key', async () => {
    const res = await handleGraphQL(post('query($h:String!){ character(hanzi:$h){ pinyin glossEn hsk } }', { h: '爱' }));
    const { data } = await res.json();
    expect(data.character).toEqual({ pinyin: 'ai4', glossEn: 'to love', hsk: 1 });
  });

  it('filters characters by HSK level', async () => {
    const res = await handleGraphQL(post('{ characters(hsk: 3, limit: 5) { hsk } }'));
    const { data } = await res.json();
    expect(data.characters).toHaveLength(5);
    expect(data.characters.every((c: { hsk: number }) => c.hsk === 3)).toBe(true);
  });

  it('exposes the federation SDL via _service', async () => {
    const res = await handleGraphQL(post('{ _service { sdl } }'));
    const { data } = await res.json();
    expect(data._service.sdl).toContain('type Character @key(fields: "hanzi")');
  });

  it('resolves entity references from another subgraph via _entities', async () => {
    const res = await handleGraphQL(
      post('query($r:[_Any!]!){ _entities(representations:$r){ ... on Character { hanzi pinyin } } }', {
        r: [{ __typename: 'Character', hanzi: '好' }],
      }),
    );
    const { data } = await res.json();
    expect(data._entities[0]).toEqual({ hanzi: '好', pinyin: 'hao3' });
  });

  it('serves the SDL on a bare GET', async () => {
    const res = await handleGraphQL(new Request('https://api.test/graphql', { method: 'GET' }));
    expect(await res.text()).toContain('type Character @key');
  });

  // Abuse limits: the API is public, so one request has to stay cheap.
  const raw = (body: string) =>
    new Request('https://api.test/graphql', { method: 'POST', headers: { 'content-type': 'application/json' }, body });

  it('refuses a query that repeats the list field under many aliases', async () => {
    // Before the limit, 400 aliases of characters(limit: 500) returned about 20 MB.
    const list = 'characters(limit:500){hanzi pinyin glossEn hsk lessonId}';
    const many = `{${Array.from({ length: 12 }, (_, i) => `a${i}:${list}`).join(' ')}}`;
    expect(many.length).toBeLessThan(MAX_QUERY_CHARS);
    const res = await handleGraphQL(post(many));
    expect(res.status).toBe(400);
    expect((await res.text()).length).toBeLessThan(200);

    const viaGet = await handleGraphQL(new Request(`https://api.test/graphql?query=${encodeURIComponent(many)}`));
    expect(viaGet.status).toBe(400);

    const few = await handleGraphQL(post(`{a:${list} b:${list}}`));
    expect(few.status).toBe(200);
  });

  it('refuses an over-long query and an over-large body', async () => {
    const long = `{ course { ${'id '.repeat(MAX_QUERY_CHARS)} } }`;
    expect((await handleGraphQL(post(long))).status).toBe(400);

    const dense = `{course{${'id '.repeat(500)}}}`; // short enough, but too many tokens
    expect(dense.length).toBeLessThan(MAX_QUERY_CHARS);
    const denseRes = await handleGraphQL(post(dense));
    expect(denseRes.status).toBe(400);
    expect(await denseRes.json()).toEqual({ error: 'query too complex' });

    const padded = JSON.stringify({ query: '{ course { id } }', variables: { pad: 'x'.repeat(MAX_BODY_BYTES) } });
    expect((await handleGraphQL(raw(padded))).status).toBe(413);

    // No Content-Length: the cap still applies while the body streams in.
    const chunk = new TextEncoder().encode('x'.repeat(8 * 1024));
    let sent = 0;
    const stream = new ReadableStream<Uint8Array>({
      pull(controller) {
        sent += 1;
        if (sent > 64) controller.close();
        else controller.enqueue(chunk);
      },
    });
    const streamed = new Request('https://api.test/graphql', { method: 'POST', body: stream, duplex: 'half' } as RequestInit);
    expect((await handleGraphQL(streamed)).status).toBe(413);
    expect(sent).toBeLessThan(10);
  });

  it('answers 400, not an unhandled error, for a body of the wrong shape', async () => {
    for (const body of ['null', '5', '"text"', '[]', '{"query": 5}']) {
      expect((await handleGraphQL(raw(body))).status, body).toBe(400);
    }
    for (const variables of ['text', 5, true, [1]]) {
      const res = await handleGraphQL(raw(JSON.stringify({ query: '{ course { id } }', variables })));
      expect(res.status, JSON.stringify(variables)).toBe(400);
    }
    const res = await handleGraphQL(raw(JSON.stringify({ query: '{ course { id } }', operationName: 5 })));
    expect(res.status).toBe(400);
  });

  it('still reports a syntax error the usual way', async () => {
    const res = await handleGraphQL(post('{ course {'));
    expect(res.status).toBe(200);
    expect((await res.json()).errors[0].message).toContain('Syntax Error');
  });
});
