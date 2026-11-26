<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# retail-frontend

Vite + React + TypeScript UI for the retail shopping assistant.

`main.py` is not application logic. It serves the built app and reverse
proxies `/api/*` to assistant-server, product-search and session-store, whose
in-cluster URLs the browser cannot resolve. It reads `ASSISTANT_SERVER_URL`,
`PRODUCT_SEARCH_URL` and `SESSION_STORE_URL` from the environment.

## Local development

The backend cannot run on a laptop (two GPU models, ChromaDB, two embedding
servers, Postgres, Redis), so dev always points at a deployed stack.

Create `.env.local` (gitignored):

```
API_TARGET=https://<deployed-frontend-host>
```

```bash
npm install
npm run dev        # http://localhost:5173
```

Vite proxies `/api` to `API_TARGET`, so the app talks to the deployed
`main.py`, which proxies onward. To use port-forwarded services instead, run
`python main.py` locally with the three URLs set and leave `API_TARGET` at its
`http://localhost:3000` default.

## Build

```bash
npm run build      # tsc -b && vite build, output in dist/
python3 main.py    # serves dist/ on :3000
```

## Deployment

`docker/build.yaml` and `values.yaml` are unchanged: the image is still
`run: python main.py` on port 3000. The Dockerfile is multi stage, building
with node and serving with python, so `dist/` and `main.py` ship together.
Deploying new assets against an older `main.py` breaks the
`/api/session/context` route.

## Backend coupling worth knowing

The product catalog is read client side from
`/api/catalog/static/catalog/spring_summer.csv`, served by product-search's
`/static/catalog` mount. It is the same file product-search ingests, so there
is no second source of truth, but it carries fields the search API drops
(`attributes`), which the product card and cart lines depend on. If that mount
or `CATALOG_DIR` changes, the storefront empties and product attributes
disappear.

Screen focus is published to session-store's per session context under the
`_convo` key, read modify write, and only while no turn is streaming.
