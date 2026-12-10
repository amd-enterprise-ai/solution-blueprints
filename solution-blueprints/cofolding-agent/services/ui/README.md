<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Web user interface

The browser app for the cofolding agent: saved conversations, a 3D structure
viewer (Mol*), molecule drawings (RDKit.js), a sketcher (Ketcher), and the
REINVENT, Boltz and ADMET results each prompt produced.

```
browser ──HTTP/WebSocket──▶ ui pod (nginx) ──proxy──▶ agent pod (dd-web) ─┬─ dd-mcp: REINVENT, jobs
                                                                           └─ Boltz, ADMET, … over HTTP
```

`dd-web` (`reinvent4_agent/web/`) is the gateway; it runs the same agent as
the terminal client. The app talks to it only through `/api`.

## Run it

- **On Kubernetes:** deploy the Helm chart and open the UI service. The
  deployment guide is `docs/DEPLOYMENT.md`.
- **Without ingress:** `kubectl port-forward svc/<release>-ui 8080:80`, then
  open <http://localhost:8080>.

## Develop

Node 20.19+ or 22.12+. Start the dev server with `npm run dev` in
`services/ui/frontend`. It reloads on every save. Set `VITE_PROXY_TARGET` to
the gateway (for example a `kubectl port-forward` to the agent pod), and
`VITE_PROXY_TOKEN` if the gateway runs with `REINVENT4_WEB_TOKEN`.
Open the dev server as `http://localhost:5173`. The proxy keeps that Host.
Thus a port-forward to the agent or to the UI Service is a correct target.
An Ingress is not, because it routes by host name.
`mock/mock_gateway.py` answers the chat only; the side panels need a real
gateway.

The event and API shapes are in `frontend/src/types/api.ts` and
`reinvent4_agent/web/events.py`; change them together.

Checks, from `services/ui/frontend`:

```bash
npx tsc -b && npx eslint src && npx vitest run && npx vite build
```

The gateway tests are `packages/tests/test_web_*.py`.

## Conventions

- Colours come from the semantic tokens in `src/index.css` (`bg-raised`,
  `text-muted`, …), never raw values.
- The layout is mobile first; `lg:` adds the side-by-side view. Touch targets
  use the `touch:` variant (`pointer: coarse`), not a width breakpoint.
- `package-lock.json` is committed; the image build runs `npm ci`.
