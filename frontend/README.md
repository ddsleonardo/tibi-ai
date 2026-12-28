# tibi-ai web UI

Svelte 5 + TypeScript + Vite. It talks to the FastAPI backend in
`src/tibiai/webui/`; Vite proxies `/api` to `localhost:8000`.

```bash
bun install
bun run dev      # http://localhost:5173, needs `uv run tibiai serve` running
bun run check    # type checks
bun run build
```

Pages live in `src/routes/`, components and API helpers in `src/lib/`.
`../start_webui.sh` starts the backend and this together.
