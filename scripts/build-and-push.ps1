<#
.SYNOPSIS
  Builds, tags, and pushes Webhook Relay Docker images to a container registry.

.PARAMETER RegistryUser
  Your Docker Hub username or registry namespace (e.g. "myusername" or "ghcr.io/myorg").

.PARAMETER Tag
  Image tag (defaults to "latest").
#>

param(
    [Parameter(Mandatory=$true)]
    [string]$RegistryUser,

    [Parameter(Mandatory=$false)]
    [string]$Tag = "latest"
)

$ErrorActionPreference = "Stop"

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host " Building & Pushing Webhook Relay Images" -ForegroundColor Cyan
Write-Host " Registry: $RegistryUser | Tag: $Tag" -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan

# 1. Build API / Worker Image
$apiImage = "${RegistryUser}/webhook-relay-api:${Tag}"
Write-Host "`n[1/4] Building Backend Image: $apiImage..." -ForegroundColor Yellow
docker build -t $apiImage ./webhook-relay
if ($LASTEXITCODE -ne 0) { throw "Backend image build failed." }

# 2. Build Frontend Dashboard Image
$frontendImage = "${RegistryUser}/webhook-relay-frontend:${Tag}"
Write-Host "`n[2/4] Building Frontend Image: $frontendImage..." -ForegroundColor Yellow
docker build -t $frontendImage ./frontend
if ($LASTEXITCODE -ne 0) { throw "Frontend image build failed." }

# 3. Push Backend Image
Write-Host "`n[3/4] Pushing Backend Image to Registry: $apiImage..." -ForegroundColor Green
docker push $apiImage
if ($LASTEXITCODE -ne 0) { throw "Pushing backend image failed. Make sure you ran 'docker login'." }

# 4. Push Frontend Image
Write-Host "`n[4/4] Pushing Frontend Image to Registry: $frontendImage..." -ForegroundColor Green
docker push $frontendImage
if ($LASTEXITCODE -ne 0) { throw "Pushing frontend image failed. Make sure you ran 'docker login'." }

Write-Host "`n Images successfully built and published!" -ForegroundColor Green
Write-Host "Backend:  $apiImage" -ForegroundColor Cyan
Write-Host "Frontend: $frontendImage" -ForegroundColor Cyan
Write-Host "On your production server, set API_IMAGE and WORKER_IMAGE to $apiImage, and FRONTEND_IMAGE to $frontendImage in .env and run:" -ForegroundColor Gray
Write-Host "docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d`n" -ForegroundColor Gray

