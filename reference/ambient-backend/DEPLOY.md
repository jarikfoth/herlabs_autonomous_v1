# Deployment

## Railway (Production)

Both backend and frontend deploy to Railway via CLI.

**IMPORTANT:** Always run `railway up` from the **repository root** (`ambient-dev/`), not from subdirectories. Railway is configured to find `jay/backend` as a subdirectory from the repo root.

### Backend

```bash
# From repo root (ambient-dev/)
cd /path/to/ambient-dev
railway up --detach
```

Uploads source, builds via Nixpacks (see `jay/backend/nixpacks.toml`), deploys the container.

### Frontend

```bash
# From repo root - switch to frontend service first
cd /path/to/ambient-dev
railway service  # Select the frontend service
railway up --detach
```

Uploads source, builds via Nixpacks, runs `npm run start`.

### Deploy Both

```bash
# From repo root
cd /path/to/ambient-dev
railway up --detach  # Deploys the currently linked service
```

### Check Deployment Status

```bash
railway status        # Show linked project/service
railway logs          # Runtime logs
railway logs --build  # Build logs
```

### Logs

```bash
# Backend logs
cd jay/backend && railway logs -n 50

# Frontend logs
cd jay/clients/web-dashboard && railway logs -n 50
```

### Configuration

Railway reads from these files:
- `railway.json` / `railway.toml` -- start command, restart policy
- `nixpacks.toml` -- build configuration (backend only)
- Environment variables are set in the Railway dashboard

### Environment Variables (Backend)

See `.env.example` for required variables:
- `SUPABASE_URL`, `SUPABASE_KEY`, `SUPABASE_SERVICE_KEY`
- `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`
- `ANTHROPIC_API_KEY`
- `DEEPGRAM_API_KEY`
- `OPENAI_API_KEY`

### Environment Variables (Frontend)

- `NEXT_PUBLIC_API_URL` -- backend API URL

## Docker (Local)

```bash
cd jay/backend
docker compose up
```

Runs the API on port 8000 and Neo4j on ports 7474/7687.

## Direct (Development)

```bash
# Backend
cd jay/backend
uvicorn src.main:app --host 0.0.0.0 --port 8000 --reload

# Frontend
cd jay/clients/web-dashboard
npm run dev
```
