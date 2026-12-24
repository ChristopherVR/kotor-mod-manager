# Sign in with Nexus Mods (OAuth 2.0 + PKCE)

Players connect the app to Nexus Mods by signing in with their Nexus account.
It follows the Nexus guide
[Using OAuth 2.0 and PKCE in your application](https://modding.wiki/en/api/oauth2-guide).
The app never asks for a password or a personal API key. If an older version
saved an API key, the app deletes it from its settings file and the OS keyring
the next time it starts.

## Registration details for Nexus Mods

| Field | Value |
| --- | --- |
| Application name | KOTOR Mod Installer |
| Short description | Downloads and installs the recommended community mod builds for Knights of the Old Republic 1 and 2 in one go, including Nexus-hosted mods, with automatic patching and conflict checks. |
| Logo | `frontend/src-tauri/icons/icon.png` (works on a dark background) |
| Source code | https://github.com/ChristopherVR/kotor-mod-manager (GPL-3.0-only) |
| Callback URI | `http://127.0.0.1:8756/nexus/oauth/callback` |
| Client type | Public (desktop app, PKCE with S256, no client secret) |
| Scopes | None (empty scope, as in the guide) |

The port never changes. The desktop app always starts its local backend on
`127.0.0.1:8756`, so the callback URI is the same on every machine.

## How it works

| Step | What the app does |
| --- | --- |
| Authorize | Opens `https://users.nexusmods.com/oauth/authorize` in the player's browser with `client_id`, `response_type=code`, `scope=` (empty), `redirect_uri`, a random `state`, `code_challenge_method=S256` and `code_challenge`. |
| Callback | The app's local backend already listens on `127.0.0.1:8756`, so the callback is a route on it. The guide recommends this kind of local listener for desktop apps. The `state` is checked before anything else. A sign-in must finish within 10 minutes, and the callback itself enforces that. Its `state` works once, and only while it is the current sign-in: one that was cancelled, timed out or replaced by a newer one is refused, even if the token swap was already under way, and any tokens it obtained are revoked instead of saved. |
| Token | POSTs `grant_type=authorization_code`, `redirect_uri`, `scope`, `client_id`, `code` and `code_verifier` to `https://users.nexusmods.com/oauth/token`. |
| Verify | Checks the access token's RS256 signature against the Nexus public key from the guide and the keys at `/oauth/discovery/keys`, then reads `user.username` and `user.membership_roles` from it. |
| API calls | Every v1 request sends `Authorization: Bearer <access token>` along with the `Application-Name` and `Application-Version` headers. |
| Approved addresses | Anything carrying the access token, a sign-in code or a refresh token goes through `scraper/nexus_http.py`. It only sends to the listed `api.nexusmods.com` endpoints the app uses (account check, file list, file details, download link, MD5 lookup, v2 GraphQL) and to `users.nexusmods.com/oauth/token`, `/revoke` and `/discovery/keys`. A redirect to another origin, or off that list, is refused, so the `Authorization` header never follows it. CDN downloads carry no credentials. |
| Finding a mod page | A mod's "View on Nexus Mods" link comes from the public v2 GraphQL search. If that finds no clear match or fails, the link opens the Nexus search page in the player's browser. The app never downloads or parses Nexus web pages. |
| Account details | Settings shows the name and Premium status from the signed access token, and the allowance Nexus reported on the last request. Opening Settings sends nothing to Nexus. The account is only checked with `users/validate.json` once per install that needs Nexus clicks, and its details are renewed with each token refresh. |
| Refresh | Before each request, the app checks `expires_in`. Once the token has expired, it swaps the refresh token for a new one. If the token endpoint says the grant is no longer valid (`invalid_grant`, or a bare 400/401), the player revoked access, so the app signs them out and asks again. |
| Temporary errors | HTTP 429, 5xx, other 4xx and network errors never end the session. After a 429 the app waits for `Retry-After` (at least 30 seconds, at most an hour) before asking the token endpoint again, and keeps using the current token while it is still valid. |
| Switching accounts | A new sign-in starts from only what Nexus sent for it. It never takes over the refresh token or any other detail of the account that was signed in before. |
| Sign out | Calls `https://users.nexusmods.com/oauth/revoke` (best effort) and deletes the local copy. |
| Storage | Tokens stay in the OS keyring (Windows Credential Manager), never in a file and never on a server. |

## Who can use the local backend

Any program or web page on the computer can reach `127.0.0.1`, so the backend
only answers the app itself (`backend/security.py`):

- The desktop app makes a random 256-bit token at every launch and gives it only
  to the backend and its own window. Every request and the WebSocket must carry
  it, so another program cannot start a sign-in or use the Nexus account.
- CORS allows only the app's own window (`http://tauri.localhost` on Windows,
  `tauri://localhost` on Linux). Requests from any other origin are refused.
- Requests addressed to any other host name are refused (DNS rebinding).
- The OAuth callback is the only path that works without the token, because the
  player's browser opens it. It needs the one-time `state` value.

Downloads keep the usual Nexus rules. Premium accounts download directly. Free
accounts download only after the player clicks "Mod manager download" on the mod
page, which hands the app an `nxm://` link.

## Testing this build

This preview has no client ID built in, so a **Nexus client ID** box sits next
to the **Sign in with Nexus Mods** button (Settings > Account, and the first-run
setup).

1. Type the client ID Nexus issued, registered with the callback URI above.
   The button turns on.
2. Press **Sign in with Nexus Mods** and approve the app on the Nexus page that
   opens. The app remembers the client ID and shows "Signed in as <name>", plus
   "Premium" when the account has it.
3. Install a build that includes a Nexus-hosted mod. The download uses the
   sign-in.
4. **Sign out** revokes the token.

Once the real client ID goes into `CLIENT_ID` in `scraper/nexus_oauth.py`, the
box disappears and the button works on its own. The `KMI_NEXUS_CLIENT_ID`
environment variable also supplies a client ID without typing it.

## No updates in the preview

The preview never checks for, announces or installs updates (`UPDATES_ENABLED`
in `backend/server.py` and `frontend/src-tauri/src/main.rs`). Testers stay on
the exact build they were given. Settings > Updates says so instead of offering
a check.
