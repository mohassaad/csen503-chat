// Symmetric end-to-end encryption (graded additional feature).
//
// Algorithm: NaCl secretbox = XSalsa20 stream cipher + Poly1305 authentication tag, from the
// TweetNaCl library (npm "tweetnacl"). It is a standard authenticated cipher, not a homemade one.
//
// Why not the browser's built-in WebCrypto (AES-GCM)? Browsers only enable crypto.subtle on HTTPS
// or localhost, and phones open the chat as http://<laptop-ip>. TweetNaCl is plain JavaScript.
//
// Key sharing: the key never travels. Everyone in a chat types the same passphrase on their own
// phone (agreed in person). Each phone derives the same 32-byte key from it, so the server only
// ever stores and forwards ciphertext.
//
// Key derivation: SHA-512 repeated 5,000 times over "passphrase + chat id". The chat id acts as a
// salt, so the same passphrase gives different keys in different chats. Known limit: this is
// weaker against guessing than a real password KDF (PBKDF2, scrypt, Argon2).
//
// Wire format of an encrypted body: base64(24-byte nonce) + "." + base64(ciphertext + 16-byte tag)

import nacl from 'tweetnacl';

const KDF_ROUNDS = 5000;
const encoder = new TextEncoder();
const decoder = new TextDecoder();

export const toBase64 = (bytes) => btoa(Array.from(bytes, (b) => String.fromCharCode(b)).join(''));
export const fromBase64 = (text) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));

/** Same passphrase + same chat id -> same 32-byte key on every phone. */
export function deriveKey(passphrase, chatId) {
  let digest = nacl.hash(encoder.encode(`csen503|${chatId}|${passphrase}`));
  for (let i = 0; i < KDF_ROUNDS; i++) digest = nacl.hash(digest);
  return digest.slice(0, nacl.secretbox.keyLength);
}

/** Encrypt with a fresh random nonce (never reused). */
export function encrypt(key, plaintext) {
  const nonce = nacl.randomBytes(nacl.secretbox.nonceLength);
  const box = nacl.secretbox(encoder.encode(plaintext), nonce, key);
  return `${toBase64(nonce)}.${toBase64(box)}`;
}

/** Decrypt; throws if the key is wrong or the ciphertext was altered (Poly1305 check fails). */
export function decrypt(key, body) {
  const [nonce, box] = String(body).split('.');
  if (!nonce || !box) throw new Error('Not an encrypted body');
  const plain = nacl.secretbox.open(fromBase64(box), fromBase64(nonce), key);
  if (!plain) throw new Error('Wrong key or corrupted message');
  return decoder.decode(plain);
}
