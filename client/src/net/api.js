// Account requests (plain HTTP, the same whichever messaging protocol is picked).

async function post(path, body) {
  const res = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error ?? `Server error (${res.status})`);
  return data; // { token, username }
}

export const register = (username, password) => post('/api/register', { username, password });
export const login = (username, password) => post('/api/login', { username, password });
