# Build an offline bundle on a networked machine, then copy dist/offline.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

uv sync --locked
uv build

Push-Location web
try {
    pnpm install --frozen-lockfile
    pnpm build
} finally {
    Pop-Location
}

$bundle = "dist\offline"
New-Item -ItemType Directory -Force $bundle | Out-Null
Copy-Item dist\*.whl, dist\*.tar.gz $bundle -Force
if (Test-Path "$bundle\web-dist") { Remove-Item -Recurse -Force "$bundle\web-dist" }
Copy-Item -Recurse web\dist "$bundle\web-dist"
uv export --format requirements.txt --no-hashes -o "$bundle\requirements.txt"
uv run python -m pip download -r "$bundle\requirements.txt" -d "$bundle\wheels"

Write-Host "offline bundle ready: $bundle"
