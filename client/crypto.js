// Symmetric end-to-end encryption: passphrase -> key, encrypt, decrypt.
//
// Algorithm: NaCl "secretbox" = XSalsa20 stream cipher + Poly1305 authenticator (authenticated
// encryption, like AES-GCM). Library: TweetNaCl (vendor/nacl.min.js, public domain). Nothing here is
// a homemade cipher.
//
// Why TweetNaCl and not the browser's WebCrypto: crypto.subtle only exists on HTTPS/localhost, and the
// phones load the page over plain http://<laptop-ip>. TweetNaCl is plain JavaScript and works anywhere.
//
// Key sharing: the key never goes through the server. Members of a chat type the same passphrase on
// their own phones (shared out of band). Each phone derives the same 32-byte key from it, salted with the
// conversation id, so the server only ever sees ciphertext.
//
// Wire format of an encrypted body:  base64(nonce, 24 bytes) + "." + base64(ciphertext + 16-byte tag)

/* global nacl */ // set by vendor/nacl.min.js, which index.html loads before this module

const KDF_ROUNDS = 5000; // repeated SHA-512 to slow down passphrase guessing (limit: not a real password-hashing KDF)
const encoder = new TextEncoder();
const decoder = new TextDecoder();

const toB64 = (bytes) => btoa(String.fromCharCode(...bytes));
const fromB64 = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));

/** Derive the 32-byte conversation key from the shared passphrase. `conversationId` must be identical on every member's phone. */
export function deriveKey(passphrase, conversationId) {
  let digest = nacl.hash(encoder.encode(`csen503:${conversationId}:${passphrase}`)); // SHA-512
  for (let i = 0; i < KDF_ROUNDS; i++) digest = nacl.hash(digest);
  return digest.slice(0, 32);
}

/** Encrypt text with a fresh random nonce. Returns the string to put in the message body. */
export function encrypt(key, plaintext) {
  const nonce = nacl.randomBytes(nacl.secretbox.nonceLength);
  const box = nacl.secretbox(encoder.encode(plaintext), nonce, key);
  return `${toB64(nonce)}.${toB64(box)}`;
}

/** Decrypt a body produced by encrypt(). Throws if the key is wrong or the data was changed (Poly1305 check). */
export function decrypt(key, payload) {
  const [n, b] = String(payload).split('.');
  if (!n || !b) throw new Error('Malformed ciphertext');
  const plain = nacl.secretbox.open(fromB64(b), fromB64(n), key);
  if (!plain) throw new Error('Wrong key or corrupted message');
  return decoder.decode(plain);
}
