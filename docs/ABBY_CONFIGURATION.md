# ABBY configuration

## Defaults

The Django settings read the existing `PANELSIGHT_` environment. ABBY is the default provider. Startup, migrations, health checks and offline tests require no API key and make no provider requests.

In development, the default `auto` workflow flags enable reference generation
and panel inspection when `PANELSIGHT_ABBY_API_KEY` is configured. Paste the
approved key into `.env` and restart `runserver`. The local worker starts when
an operator explicitly queues work. Use **Resume local worker** for interrupted
queued or processing work. Explicit `false` flags disable the corresponding
workflow. Production and testing do not enable workflows through `auto`.

| Variable | Default |
| --- | --- |
| `PANELSIGHT_INFERENCE_PROVIDER` | `abby` |
| `PANELSIGHT_ABBY_BASE_URL` | `https://api.abby.abb.com` |
| `PANELSIGHT_ABBY_API_KEY` | Empty |
| `PANELSIGHT_ABBY_MODEL` | `gemini-3.8-flash` |
| `PANELSIGHT_ABBY_CHAT_PATH` | `/api/v1/chat/completions` |
| `PANELSIGHT_ABBY_AUTH_HEADER` | `Authorization` |
| `PANELSIGHT_ABBY_AUTH_SCHEME` | `Bearer` |
| `PANELSIGHT_ABBY_CONNECT_TIMEOUT_SECONDS` | 10 |
| `PANELSIGHT_ABBY_REQUEST_TIMEOUT_SECONDS` | 90 |
| `PANELSIGHT_ABBY_MAX_OUTPUT_TOKENS` | 4096 |
| `PANELSIGHT_ABBY_VERIFY_MAX_OUTPUT_TOKENS` | 256 |

The client permits the approved HTTPS host on port 443 only. TLS verification is required, redirects are disabled and environment proxies are ignored. A corporate CA bundle can be supplied through `PANELSIGHT_ABBY_CA_BUNDLE`. Use `none` for the authentication scheme when an approved gateway configuration requires a raw key header. No direct Gemini provider or fallback is implemented.

## Capability status

The chat endpoint, bearer authentication, file image part, JSON object response format and response envelope match the [reference client](https://github.com/vipulahire1357-png/ABB_PanelSight/blob/d253e9ab70ed4db2c61ace727331c94051599523/inspection_engine/abby_client.py). The [reference configuration](https://github.com/vipulahire1357-png/ABB_PanelSight/blob/d253e9ab70ed4db2c61ace727331c94051599523/inspection_engine/config.py) also supplies the default model name. Public gateway documentation and live confirmation were unavailable during integration. Model availability remains unverified.

Strict JSON Schema, OpenAI image URL parts, reasoning effort and temperature require gateway-owner confirmation. Set `PANELSIGHT_ABBY_CONFIRMED_CAPABILITIES` to a comma-separated list of the confirmed values `json_schema`, `openai_image_url`, `reasoning_effort` and `temperature` as needed. Then configure the matching option. Unconfirmed options are rejected. The default sends no reasoning or temperature parameters. There is no automatic format fallback or explicit gateway caching.

The default response mode is `json_object` with the `abby_file` image style. The gateway may reject these reference settings. Record the gateway owner's confirmed endpoint, model, authentication, image format, response format and quota before live use. A rejected capability is reported without an automatic retry in another format.

## Secure key entry

Use a deployment secret store in production. For a local PowerShell session, prompt without echoing the key. Run this in a fresh shell and close it when finished.

```powershell
$Secret = Read-Host "ABBY API key" -AsSecureString
try {
    $env:PANELSIGHT_ABBY_API_KEY = [System.Net.NetworkCredential]::new("", $Secret).Password
    # Run the explicitly authorized command below when ready.
} finally {
    Remove-Item Env:PANELSIGHT_ABBY_API_KEY -ErrorAction SilentlyContinue
    $Secret.Dispose()
}
```

Place the live command inside the `try` block. Environment variables override `.env`. Keep `.env`, database files and private storage out of source control. Avoid putting keys in command arguments, shell history, logs or screenshots.

## Offline operation

Prepare an acquisition in the existing Inspection Setup or Inspection page. Use its UUID and owner in the command below. The default mock supplies synthetic observations labelled `MOCK` and performs no OCR or network requests.

```powershell
$Owner = Read-Host "Acquisition owner username"
$Acquisition = Read-Host "Prepared acquisition UUID"
.\.venv\Scripts\python.exe manage.py inspect_acquisition --owner $Owner --acquisition $Acquisition --purpose inspection
```

Use `--purpose golden_reference` for an ADMIN-owned setup acquisition. A successful run prints a run UUID. The private directory `EVIDENCE_ROOT/engine-tests/<run UUID>` contains a manifest, result JSON, annotation PNG, metrics JSON and issues JSON. Restrict the evidence root using OS permissions, including NTFS ACLs on Windows. The application exposes no public route for these files.

```powershell
$Run = Read-Host "Private run UUID to remove"
.\.venv\Scripts\python.exe manage.py inspect_acquisition --owner $Owner --cleanup $Run
```

## Authorized live operation

Obtain approval for the image transfer, gateway account, quota and one paid request. Configure the key securely as above. The command validates ownership and the acquisition again. Live mode disables retries, caching and targeted verification and permits one request.

```powershell
.\.venv\Scripts\python.exe manage.py inspect_acquisition --owner $Owner --acquisition $Acquisition --purpose inspection --live --authorize-paid-requests
```

If a request times out after submission or the gateway returns an ambiguous error, the result records the ambiguity. Reconcile with the gateway owner before manually initiating another run. Live accuracy, latency, token use and cost require approved representative evaluation.
