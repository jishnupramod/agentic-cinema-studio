# studio web

React + TypeScript + Vite front end for `studio`. The build goes to `src/studio/static/` (git-ignored).

- `npm --prefix web install`, `npm --prefix web test -- --run`, `npm --prefix web run build`
- Dev: start `uv run studio --no-open` (port 8787), run `npm --prefix web run dev`, and open
  `http://localhost:5173/api/health?key=<the key printed by studio>` once (proxied to studio, so it sets the HttpOnly
  cookie for the dev origin), then use `http://localhost:5173/`. `/api` and `/media` are proxied.
