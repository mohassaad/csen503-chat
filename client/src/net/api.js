// Account requests over plain HTTP (contract section 2), the same whichever messaging protocol is used.
//   POST /api/register {user,password} -> {ok:true}    or an err frame {t:'err',code,msg}
//   POST /api/login    {user,password} -> {token,user} or an err frame

// Registration rules (B11), checked here so the user gets an answer before any request.
// The server checks them again; these only give a faster, clearer message.
export const USERNAME_RE = /^[A-Za-z0-9_]{3,20}$/;
export const MIN_PASSWORD = 6;

export function checkCredentials(user, password) {
  if (!USERNAME_RE.test(user)) return 'Username: 3 to 20 letters, digits or _.';
  if (password.length < MIN_PASSWORD) return `Password: at least ${MIN_PASSWORD} characters.`;
  return null;
}

const ERR_TEXT = {
  bad_frame: 'The server rejected the request.',
  bad_token: 'Wrong username or password.',
  rate: 'Too many attempts, wait a moment.',
  server: 'Server error, try again.',
};

async function post(path, body) {
  let res;
  try {
    res = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  } catch {
    throw new Error('Cannot reach the server.');
  }
  const data = await res.json().catch(() => ({}));
  if (data.t === 'err' || !res.ok) throw new Error(data.msg || ERR_TEXT[data.code] || `Server error (${res.status})`);
  return data;
}

export const register = (user, password) => post('/api/register', { user, password });
export const login = (user, password) => post('/api/login', { user, password });
