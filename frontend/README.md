# Frontend

A React app (Create React App, Tailwind). The server in `backend/` serves the built version, so to use Fantasy you only
need to build it once: see [INSTALL.md](../INSTALL.md).

After a change, build it again and reload the page:

```powershell
powershell -ExecutionPolicy Bypass -File ops\windows\build-frontend.ps1     # from the repo folder
```

To work on it with live reload, put `FANTASY_CORS_ORIGINS=http://localhost:3001` in `.env`, restart the server, and point
the development server at the API:

```powershell
$env:REACT_APP_API_URL = 'http://127.0.0.1:5001/api'
npm.cmd --prefix frontend start                                             # http://localhost:3001
```

The colours come from the themes in `tailwind.config.js`. `src/services/api.js` makes every API call, and
[docs/api.md](../docs/api.md) lists them.
