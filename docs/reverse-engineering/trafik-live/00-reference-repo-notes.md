# Reference repo notes: REA

## Source inspected

- Repository: <https://github.com/morluto/rea>
- README: <https://github.com/morluto/rea/blob/main/README.md>
- Method: <https://rea.tools/guides/browser/> and `.agents/skills/reverse-engineer-anything/SKILL.md`
- Package manifest: <https://github.com/morluto/rea/blob/main/package.json>
- Repository guidance: <https://github.com/morluto/rea/blob/main/AGENTS.md>

The repo was read through GitHub's published README, manifest and guidance, plus the maintained skill and browser guide. It was not cloned into the workspace. This was enough to identify the relevant web investigation workflow without installing or modifying the REA toolchain.

## What REA does

REA is a local reverse-engineering toolkit with shared CLI and MCP workflows. It analyzes shipped JavaScript/Electron applications, websites and runtime/network activity, then returns findings with evidence provenance, coverage and limitations. Its repository guidance says to distinguish observations, derivations, inferences and unknowns. For website investigation, its worked browser guide links one user action to captured requests and their JavaScript initiators; the skill calls out origin coverage and excluded traffic as limits that must be checked.

## Relevant workflow and tools

The relevant REA browser guide uses Chrome/Chromium/Edge with remote debugging, then:

1. List browser targets with `list-browser-targets`.
2. Capture one short, declared interaction window with `inspect-web-page`, including accessibility text and JSON body shapes.
3. Read the recorded request URL, status, response structure and initiator.
4. Inspect captured script sources to connect a request to client code.
5. For a SPA whose data APIs use another origin, add the page and observed API origins to the capture's allowed origins; report exclusions rather than treating them as absent.

The guide's example uses a 10-second observation window. For static JavaScript trees the skill recommends `analyze-javascript-application` and complete saved Evidence; that workflow is not a substitute for runtime browser capture.

## Dependencies and availability

The inspected `package.json` originally identified `rea-agents` version `7.1.0`, exposes `rea` and `rea-agents` CLI commands, and requires Node `^22.23.4 || ^24.22.1 || >=26.12.1`. Its package manager pin is `npm@11.21.3`. The local runtime initially had Node `v22.13.1` and npm `10.9.2`; after the user selected a side-by-side installation, `fnm` 1.39.0 and Node `v24.22.1` were installed. The Node 24 installation includes npm `11.19.1`; this satisfies the Node engine. The `npm@11.21.3` value is the REA source repository's package-manager pin, not the CLI package's Node engine.

The published REA CLI package was installed locally at `D:\trafiklive\.tools\rea-agents` (no source build was required). Installed version: `rea-agents@7.2.0`. Invoke it from PowerShell with the fnm-selected Node active:

```powershell
fnm env --shell powershell | Out-String | Invoke-Expression
fnm use 24.22.1
.\.tools\rea-agents\node_modules\.bin\rea.cmd --version
.\.tools\rea-agents\node_modules\.bin\rea.cmd mcp doctor --json
```

Smoke checks passed: `rea.cmd --version` returned `7.2.0`; `rea mcp doctor --json` returned `healthy: true`, 288/288 expected tools, 6/6 prompts, matching package/catalog identity, and a successful target-free MCP request. After user approval of the dry-run plan, REA setup registered the server in `C:\Users\Aldi Nova\.codex\config.toml`, created `C:\Users\Aldi Nova\.codex\config.toml.rea.backup`, and installed the skill under `C:\Users\Aldi Nova\.agents\skills\reverse-engineer-anything`. The persisted command points to `C:\Users\Aldi Nova\AppData\Roaming\fnm\node-versions\v24.22.1\installation\node.exe`; direct verification returned `v24.22.1`. The post-setup MCP doctor returned healthy with 288/288 tools and 6/6 prompts. Restart Codex to load the registration and skill.

npm warned that the optional `frida@17.31.1` install script was blocked by npm's install-script policy. This is not needed for the browser/website workflow and was not approved or run. No additional Playwright package was installed; REA's browser capture workflow uses an existing Chrome/Chromium/Edge instance with remote debugging when needed.

## Application to trafik.live

The REA evidence discipline was applied to the live page with a short browser session, passive resource inventory, and two explicit UI actions (open route details and switch to the stops tab). No location permission was granted. Findings below label the basis and limits for each claim. Browser asset inventory exposed resource URLs and initiator kinds, but not request/response headers, HTTP status codes, bodies for most JSON assets, or open WebSocket/SSE frames. A secondary HTTP reader could read `/api/meta` but could not resolve the host for other targeted resources in this environment. Consequently, those records are listed as observed resource URLs with unverified status/body rather than fabricated payload schemas.

## Phase plan used

1. **Frontend and routes:** record title, metadata, module entry points, visible tabs, map DOM and same-site navigation links.
2. **Network and data:** inventory resources from the rendered page; inspect the public metadata response; identify API/data/tile/stream patterns and separate direct observation from inferred request semantics.
3. **Client and state:** exercise a single route and stops view; record fallback text, filter controls and URL state; inspect console errors and map DOM. Do not request device location.
4. **Limits:** explicitly note that framework bundle logic, API schemas, response statuses/headers and real-time frames were not exposed by available tooling; do not infer them.
5. **Blueprint:** derive a lawful, independently sourced architecture from verified UI behavior and mark unverified implementation assumptions.
