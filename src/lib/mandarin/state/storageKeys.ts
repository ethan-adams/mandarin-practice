// Plain-module home for the localStorage keys that the sync layer gathers. Kept
// out of the .svelte.ts state modules so pure TypeScript (and its vitest tests)
// can import the key names without pulling Svelte runes through the compiler.
// The SRS and practice-day keys already live in plain modules (logic/srs.ts,
// logic/sessionStats.ts) and are imported from there.

export const listeningStorageKey = 'mandarin-practice-listening-results-v1';
/** How many listening rounds you got right, as a bare number string. It used to
 *  live under listeningStorageKey, which sync expects to hold a JSON list, so a
 *  stored count made every progress sync fail. */
export const listeningCorrectStorageKey = 'mandarin-practice-listening-correct-v1';
export const listeningCountStorageKey = 'mandarin-practice-listening-count-v1';
export const pronunciationEvidenceStorageKey = 'mandarin-practice-pronunciation-evidence-v1';

/** The signed account token (see account/accountController.svelte.ts). Read by
 *  the transcribe client so signed-in learners get the higher rate limit. */
export const accountTokenStorageKey = 'mandarin-account-token-v1';

type KeyValueStore = Pick<Storage, 'getItem' | 'setItem'>;

/** Read the listening correct count, moving an old count out of
 *  listeningStorageKey if one is still there. */
export function readListeningCorrect(storage: KeyValueStore): number {
  const current = storage.getItem(listeningCorrectStorageKey);
  if (current != null) {
    const n = Number(current);
    return Number.isSafeInteger(n) && n >= 0 ? n : 0;
  }
  const legacy = storage.getItem(listeningStorageKey);
  if (legacy != null && /^\d+$/.test(legacy.trim())) {
    const n = Number(legacy);
    const count = Number.isSafeInteger(n) ? n : 0;
    storage.setItem(listeningCorrectStorageKey, String(count));
    storage.setItem(listeningStorageKey, '[]');
    return count;
  }
  return 0;
}
