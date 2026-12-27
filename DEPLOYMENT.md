# Deployment

Database on Neon (Sydney, already set up), API on Render (Singapore), web app on Vercel. Render has no Sydney region, so Singapore is the closest. All free plans.

Do the steps in order. Never commit `env.txt` or `.env`.

## 1. Database: nothing to do

Use the existing Neon project. Its tables and menu are already loaded. The connection string is `DATABASE_URL` in `env.txt`. Copy only the part from `postgresql://` to the end, without quotes.

## 2. API on Render

1. Go to https://dashboard.render.com and log in with GitHub.
2. **New → Blueprint** → choose the `twiggy-genie` repo. Render reads `render.yaml`.
3. Fill in the four values:

   | Key | Value |
   |---|---|
   | `DATABASE_URL` | from `env.txt` |
   | `NEBIUS_API_KEY` | from `env.txt` |
   | `DEEPGRAM_API_KEY` | from `env.txt` |
   | `CORS_ORIGINS` | `http://localhost:5173` (changed in step 4) |

4. Click **Apply** and wait until the service is **Live**.
5. Copy the service URL, for example `https://twiggy-genie-api.onrender.com`. This is `<render-url>` below.
6. Open `<render-url>/health`. Expected:

   ```json
   {"ok":true,"dishes":3000,"llm":true,"voice":true}
   ```

   `llm: false` or `voice: false` means that API key is missing.

## 3. Web app on Vercel

1. Go to https://vercel.com/new and import the same repo.
2. Set **Root Directory** to `frontend`. Vercel detects Vite by itself.
3. Add one environment variable, with no `/` at the end:

   | Key | Value |
   |---|---|
   | `VITE_API_URL` | `<render-url>` |

4. Click **Deploy** and copy the main domain, for example `https://twiggy-genie.vercel.app`. This is `<vercel-url>` below. Do not use the longer per-deployment address.

If you change `VITE_API_URL` later, redeploy: it is built into the page.

## 4. Connect the two

On Render: service → **Environment** → set `CORS_ORIGINS` to `<vercel-url>`, with `https://` and no `/` at the end. Save and wait until the service is Live again.

Until this is done, the site stays on "Waking the kitchen".

## 5. Keep it awake

Render's free plan sleeps after 15 idle minutes, and automated tests may time out while it wakes.

At https://uptimerobot.com add an **HTTP(s)** monitor for `<render-url>/health`, every 5 minutes.

## 6. Check the live site

In an incognito window, open `<vercel-url>`:

- [ ] Start ordering with a vegetarian profile and a peanut allergy
- [ ] "show me something spicy under 300", then "add the first one": a preview appears and nothing is ordered
- [ ] "yes": the order is placed and its status changes live
- [ ] "add a chicken biryani": refused
- [ ] Microphone: speak, and hear the reply
- [ ] Sign up, log out, log in
- [ ] Refresh the page while logged in

Then test the MCP server from the project folder (PowerShell):

```powershell
cd backend
.venv\Scripts\python evals\mcp_check.py --api <render-url>
```

Expected: `15/15 passed`.

Get a test token by hand:

```powershell
Invoke-RestMethod -Method Post "<render-url>/api/eval/token" -ContentType "application/json" -Body '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

## 7. Finish the README and submit

1. In `README.md`, replace every `ADD-VERCEL-URL` and `ADD-RENDER-URL`.
2. Commit and push:

   ```powershell
   git add README.md DEPLOYMENT.md
   git commit -m "Add live links and deployment guide"
   git push
   ```

3. Submit the GitHub link, `<vercel-url>` and the three lines. Links lock once submitted.

## If something goes wrong

| Problem | Fix |
|---|---|
| Site stays on "Waking the kitchen" | Open `<render-url>/health`. If it works, `CORS_ORIGINS` or `VITE_API_URL` is wrong: check `https://`, the spelling and the final `/` |
| Render build or start fails | Read the last lines of **Logs**. Most often `DATABASE_URL` is incomplete or still has quotes |
| `/health` works but login fails | The database connection string is wrong or the Neon project is paused |
| No voice | `voice` must be `true` in `/health`, the page must use `https`, and the microphone must be allowed |
| Vercel cannot find `package.json` | **Root Directory** is not `frontend` |

## Faster replies: move the database to Singapore (3 minutes)

Every action makes several database trips, and Sydney is far from the API. To move:

1. In Neon, create a new project in **AWS Asia Pacific (Singapore)** and copy its connection string.
2. On Render, replace `DATABASE_URL` and save.

Tables, menu and demo login are created on the first start. Accounts and orders in the Sydney database are not copied. Nothing on Vercel changes.
