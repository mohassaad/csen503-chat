"""Owner: Assaad. Random session tokens in a table in server memory (B12): create at login, look up on hello/SSE/POST, drop at logout. Sessions are lost on restart, which is accepted.

Spec: docs/contract.md section 2.

A user may hold several tokens at once (phone and laptop). Tokens are 256-bit random strings, so they
cannot be guessed; lookup is one dict access.
"""

import secrets


class Sessions:
    def __init__(self):
        self._tokens = {}  # token -> username

    def create(self, user):
        token = secrets.token_urlsafe(32)
        self._tokens[token] = user
        return token

    def user_for(self, token):
        """Username that owns `token`, or None for an unknown or malformed token."""
        if not isinstance(token, str):
            return None
        return self._tokens.get(token)

    def drop(self, token):
        self._tokens.pop(token, None)

    def drop_user(self, user):
        for token in [t for t, u in self._tokens.items() if u == user]:
            del self._tokens[token]

    def __len__(self):
        return len(self._tokens)
