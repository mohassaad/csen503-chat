// The one place the app gets its transport from.
//
// The real transport is client/src/net/transport.js, owned by Ahmed (A3, A4, C6). Until it is on main,
// devTransport.js (same interface, built from the contract) stands in so the app can be built and
// tested. import.meta.glob does not fail when the file is missing, so this works before and after.
// Expected interface: see README.md in this folder.

import { createTransport as createDevTransport } from './devTransport.js';

const real = import.meta.glob('./transport.js', { eager: true })['./transport.js'];

export const PROTOCOLS = { ws: 'WebSocket', sse: 'SSE + POST' };

/** Protocol setting (C6): localStorage.protocol, 'ws' by default. */
export function getProtocol() {
  try {
    return localStorage.getItem('protocol') === 'sse' ? 'sse' : 'ws';
  } catch {
    return 'ws';
  }
}

export function setProtocol(protocol) {
  try {
    localStorage.setItem('protocol', protocol);
  } catch {
    /* storage blocked: the setting lasts until reload */
  }
}

/**
 * @param {{token: string, getLastSeq: () => number}} options
 * @returns {{connect(): void, send(frame: object): boolean, close(): void, on(event: string, fn: Function): void}}
 */
export function createTransport(options) {
  const make = real?.createTransport ?? real?.default;
  if (typeof make !== 'function') return createDevTransport(options);
  // Accept either a factory function or a class.
  return /^class\b/.test(Function.prototype.toString.call(make)) ? new make(options) : make(options);
}

export const usingDevTransport = !(real?.createTransport ?? real?.default);
