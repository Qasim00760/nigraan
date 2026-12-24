# Deploy Nigraan for free

Everything below uses free plans: Supabase (Postgres), Vercel (API and dashboard) and GitHub Actions.

## 1. Database: Supabase

1. Create a project (region close to you, for example Singapore). Keep the database password somewhere safe.
2. Open **Connect** and copy the **Transaction pooler** connection string (port `6543`). This is
   `DATABASE_URL`; leave `[YOUR-PASSWORD]` in it as it is.

Tables are created by the API on its first start.

No free project left? Use the database of an existing project and set `DB_SCHEMA` to `nigraan`. All
tables then live in their own schema, apart from the other app's tables.

## 2. Secrets you make up yourself

- `ADMIN_TOKEN`: a long random string (32+ characters). Needed to approve or reject actions.
- `SEED_PROJECT_KEY`: the agent's API key. Must start with `ngr_` and be 24+ characters.

Never put them in the code or in chat.

## 3. API on Vercel

New Project, import this repository, **Root Directory** `backend`. Environment variables:

| Name | Value |
|---|---|
| `DATABASE_URL` | the Supabase transaction pooler string, placeholder included |
| `DATABASE_PASSWORD` | the database password |
| `DB_SCHEMA` | `nigraan` (only when sharing a database) |
| `ADMIN_TOKEN` | your admin token |
| `SEED_PROJECT_SLUG` | `law-helper` |
| `SEED_PROJECT_NAME` | `Pakistan Law Helper` |
| `SEED_PROJECT_DESCRIPTION` | `RAG legal Q&A over 11 Pakistani laws` |
| `SEED_PROJECT_KEY` | your `ngr_...` key |

Check `https://<api>.vercel.app/health` returns `{"status":"ok"}` and `/docs` shows the API.

## 4. Dashboard on Vercel

New Project, same repository, **Root Directory** `dashboard`, framework Vite. Environment variable
`VITE_API_URL` = the API URL from step 3 (no trailing slash).

## 5. Eval workflow on GitHub

Repository **Settings > Secrets and variables > Actions**:

- Variable `NIGRAAN_URL` = the API URL
- Secret `NIGRAAN_API_KEY` = your `ngr_...` key
- Secrets `GEMINI_API_KEY` and `GROQ_API_KEY`

Then **Actions > Eval - Pakistan Law Helper > Run workflow**.
