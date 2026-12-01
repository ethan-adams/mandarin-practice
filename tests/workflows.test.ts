import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

// A tag such as @v4 can be moved to new code by whoever controls the action's
// repository. A full commit SHA cannot. Dependabot keeps the SHAs current.
const dir = join(process.cwd(), '.github', 'workflows');
const files = readdirSync(dir).filter((name) => /\.ya?ml$/.test(name));

describe('GitHub workflows', () => {
  it('pin every action to a full commit SHA', () => {
    const uses = files.flatMap((name) =>
      [...readFileSync(join(dir, name), 'utf8').matchAll(/^\s*-?\s*uses:\s*(\S+)/gm)].map((m) => `${name}: ${m[1]}`),
    );
    expect(uses.length).toBeGreaterThan(0);
    for (const use of uses) expect(use).toMatch(/@[0-9a-f]{40}$/);
  });

  it('never run on pull_request_target and never keep the checkout token', () => {
    for (const name of files) {
      const text = readFileSync(join(dir, name), 'utf8');
      expect(text, name).not.toContain('pull_request_target');
      const checkouts = text.match(/uses:\s*actions\/checkout@/g)?.length ?? 0;
      const dropped = text.match(/persist-credentials:\s*false/g)?.length ?? 0;
      expect(dropped, name).toBe(checkouts);
    }
  });
});

describe('checked-in scripts', () => {
  it('carry no home directory paths', () => {
    const text = readFileSync(join(process.cwd(), 'factory', 'scripts', 'upload_audio.sh'), 'utf8');
    expect(text).not.toMatch(/\/(Users|home)\/[A-Za-z]/);
  });
});
