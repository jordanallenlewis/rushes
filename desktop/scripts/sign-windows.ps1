# Sign one file with Azure Trusted Signing. Tauri calls this for the app, uv, the uninstaller and the installer
# (bundle.windows.signCommand, set by .github/workflows/desktop-release.yml). No key and no password exists here: the
# workflow's own identity (OIDC) gets a short-lived Azure login, and the private key never leaves Microsoft's HSM.
param([Parameter(Mandatory = $true)][string]$File)
$ErrorActionPreference = 'Stop'

foreach ($name in 'AZURE_TENANT_ID', 'AZURE_CLIENT_ID', 'AZURE_SIGNING_ENDPOINT', 'AZURE_SIGNING_ACCOUNT', 'AZURE_SIGNING_PROFILE',
    'AZURE_SIGNING_CLIENT_VERSION', 'AZURE_SIGNING_CLIENT_SHA256') {
    if (-not [Environment]::GetEnvironmentVariable($name)) { throw "$name is not set (docs/desktop.md, Signing setup)" }
}

# Microsoft's plug-in for signtool, once per job, and only the exact file the owner checked.
$work = Join-Path $env:RUNNER_TEMP 'trusted-signing'
$dlib = Join-Path $work 'client/bin/x64/Azure.CodeSigning.Dlib.dll'
if (-not (Test-Path $dlib)) {
    New-Item -ItemType Directory -Force $work | Out-Null
    $zip = Join-Path $work 'client.zip'
    $package = 'microsoft.trusted.signing.client'
    $version = $env:AZURE_SIGNING_CLIENT_VERSION
    Invoke-WebRequest "https://api.nuget.org/v3-flatcontainer/$package/$version/$package.$version.nupkg" -OutFile $zip
    $hash = (Get-FileHash $zip -Algorithm SHA256).Hash
    if ($hash -ne $env:AZURE_SIGNING_CLIENT_SHA256) { throw "the signing client's SHA-256 is $hash, not the one that was set" }
    Expand-Archive $zip (Join-Path $work 'client')
}

$signtool = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\x64\signtool.exe" |
    Sort-Object { [version]$_.Directory.Parent.Name } | Select-Object -Last 1
if (-not $signtool) { throw 'signtool.exe is not installed (Windows SDK)' }

$metadata = Join-Path $work 'metadata.json'
@{
    Endpoint               = $env:AZURE_SIGNING_ENDPOINT
    CodeSigningAccountName = $env:AZURE_SIGNING_ACCOUNT
    CertificateProfileName = $env:AZURE_SIGNING_PROFILE
    # only the login below
    ExcludeCredentials     = @('EnvironmentCredential', 'ManagedIdentityCredential', 'WorkloadIdentityCredential',
        'SharedTokenCacheCredential', 'VisualStudioCredential', 'AzurePowerShellCredential', 'InteractiveBrowserCredential')
} | ConvertTo-Json | Set-Content $metadata

# A new login for every file: GitHub's identity token lives for minutes, a build takes longer.
$ask = "$env:ACTIONS_ID_TOKEN_REQUEST_URL&audience=api://AzureADTokenExchange"
$identity = (Invoke-RestMethod $ask -Headers @{ Authorization = "bearer $env:ACTIONS_ID_TOKEN_REQUEST_TOKEN" }).value
az login --service-principal --username $env:AZURE_CLIENT_ID --tenant $env:AZURE_TENANT_ID --federated-token $identity `
    --allow-no-subscriptions --output none
if ($LASTEXITCODE -ne 0) { throw 'the Azure login failed' }

& $signtool.FullName sign /v /fd SHA256 /tr 'http://timestamp.acs.microsoft.com' /td SHA256 /dlib $dlib /dmdf $metadata $File
if ($LASTEXITCODE -ne 0) { throw "signtool did not sign $File" }
