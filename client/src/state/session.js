// The login session {user, token}, kept in localStorage so a reload or a phone that slept rejoins
// without typing. The token is useless after a server restart (B12); the app then asks to log in again.

const KEY = 'csen503:session';

export function loadSession() {
  try {
    const s = JSON.parse(localStorage.getItem(KEY));
    return s?.user && s?.token ? s : null;
  } catch {
    return null;
  }
}

export function saveSession(session) {
  try {
    if (session) localStorage.setItem(KEY, JSON.stringify(session));
    else localStorage.removeItem(KEY);
  } catch {
    /* storage blocked: the session lasts until reload */
  }
}
