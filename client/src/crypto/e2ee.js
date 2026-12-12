// End-to-end encryption, ported from client/legacy/crypto.js (decisions C2, C3, C4; contract section 6).
//
// Algorithm: NaCl secretbox = XSalsa20 stream cipher + Poly1305 tag (authenticated encryption), from
// TweetNaCl (npm "tweetnacl", public domain). Nothing here is a homemade cipher.
//
// Why not WebCrypto: crypto.subtle only exists on HTTPS or localhost, and phones open the page over
// plain http://<laptop-ip> (A7). TweetNaCl is plain JavaScript and works anywhere.
//
// Key model (C2): optional shared passphrase per chat, typed by every member on their own phone and
// agreed in person. The key never leaves the phone and is kept in memory only.
//
// Key derivation (C4): SHA-512 repeated 5,000 times over "csen503:<chat id>:<passphrase>". The chat id
// is the salt, so the same passphrase gives different keys in different chats. Must stay byte-for-byte
// identical to client/legacy/crypto.js and bench/encryption_compare.py. Known limit: weaker against
// guessing than a real password KDF (PBKDF2, scrypt, Argon2).
//
// Wire format of an encrypted body:  base64(24-byte nonce) "." base64(ciphertext + 16-byte tag)

import nacl from 'tweetnacl';

export const KDF_ROUNDS = 5000;
const encoder = new TextEncoder();
const decoder = new TextDecoder();

// Chunked so long messages do not overflow the argument limit of String.fromCharCode.
export function toBase64(bytes) {
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}
export const fromBase64 = (text) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));

/** Same passphrase + same chat id -> same 32-byte key on every phone. */
export function deriveKey(passphrase, chatId) {
  let digest = nacl.hash(encoder.encode(`csen503:${chatId}:${passphrase}`)); // SHA-512
  for (let i = 0; i < KDF_ROUNDS; i++) digest = nacl.hash(digest);
  return digest.slice(0, nacl.secretbox.keyLength);
}

/** Encrypt with a fresh random nonce (never reused). Returns the string to put in `body`. */
export function encrypt(key, plaintext) {
  const nonce = nacl.randomBytes(nacl.secretbox.nonceLength);
  const box = nacl.secretbox(encoder.encode(plaintext), nonce, key);
  return `${toBase64(nonce)}.${toBase64(box)}`;
}

/** Decrypt a body made by encrypt(). Throws if the key is wrong or the data was changed. */
export function decrypt(key, body) {
  const [nonce, box] = String(body).split('.');
  if (!nonce || !box) throw new Error('Not an encrypted body');
  const plain = nacl.secretbox.open(fromBase64(box), fromBase64(nonce), key);
  if (!plain) throw new Error('Wrong key or corrupted message');
  return decoder.decode(plain);
}
