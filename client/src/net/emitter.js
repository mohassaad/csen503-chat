// Small helpers shared by both transports and the chat store.

/** Minimal event emitter: on(event, fn) returns an unsubscribe function. */
export class Emitter {
  #handlers = new Map();

  on(event, fn) {
    if (!this.#handlers.has(event)) this.#handlers.set(event, new Set());
    this.#handlers.get(event).add(fn);
    return () => this.#handlers.get(event).delete(fn);
  }

  emit(event, ...args) {
    for (const fn of this.#handlers.get(event) ?? []) fn(...args);
  }
}

/** Retry delay: 0.5 s, 1 s, 2 s, 4 s, then 5 s. */
export const backoff = (attempt) => Math.min(500 * 2 ** attempt, 5000);
