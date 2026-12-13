# Client portal front end (revivecapclientportal.com — Netlify site `revivecapclientportal`, ab3d82d4-2f4e-4e39-ada7-2caaa3be2059)

- `live-6adc1670.index.html` = what was live before Portal 2.0 (Netlify deploy 6adc1670, md5 1b27328e21a4bda92078494f0757a25e). Rollback = publish deploy 6adc1670.
- `index.html` = Portal 2.0 page, built by `python3 apply_portal2.py live-6adc1670.index.html index.html` (every anchor asserted once).
- Deploy ONLY AFTER the API on main has /auth/code/* and /me/portal (check: POST /auth/code/start returns 200, not 404).
- Test: `bash e2e/reset.sh` (real API on throwaway SQLite, codes written to /var/tmp/p2codes.jsonl), serve this folder with API_BASE swapped to http://127.0.0.1:8771 as site.html on :8772, then `node e2e/portal2.e2e.mjs <shots dir>` → 35/35.
