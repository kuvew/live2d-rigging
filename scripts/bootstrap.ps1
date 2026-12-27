#requires -Version 5.1
<#
.SYNOPSIS
Prepare or run the Live2D creation pipeline on Windows x64.
.EXAMPLE
.\scripts\bootstrap.ps1 -Prepare
.EXAMPLE
.\scripts\bootstrap.ps1 -Image art.png -Plan plan.json -Out .\model -Offline
.NOTES
Use a private, trusted cache. It contains executable tools and a Python environment.
-EditorPath accepts CubismEditor5.exe or its folder. -Prepare also prepares the exporter.
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [string] $Image,
    [string] $Plan,
    [string] $Out,
    [string] $Cache = (Join-Path $env:LOCALAPPDATA 'live2d-rigging\v3'),
    [switch] $Offline,
    [switch] $Prepare,
    [string] $EditorPath = $env:CUBISM_EDITOR_PATH
)
Set-StrictMode -Version 3.0
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$PSNativeCommandUseErrorActionPreference = $false

function Get-AbsolutePath([string] $Path) {
    return $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
}

function Find-CubismEditor {
    if ($EditorPath) {
        $item = Get-Item -LiteralPath $EditorPath
        if (-not $item.PSIsContainer) {
            if ($item.Name -notmatch '^CubismEditor\d*\.exe$') { throw 'Expected a CubismEditor executable.' }
            return $item.FullName
        }
        $folders = @($item)
    } else {
        $folders = Get-ChildItem -LiteralPath $env:ProgramFiles -Directory -Filter 'Live2D Cubism*' |
            Sort-Object -Property {
                if ($_.Name -match '(\d+\.\d+)') { [version]$Matches[1] } else { [version]'0.0' }
            } -Descending
    }
    foreach ($folder in $folders) {
        $exe = Get-ChildItem -LiteralPath $folder.FullName -Filter 'CubismEditor*.exe' -File |
            Where-Object { $_.Name -match '^CubismEditor\d*\.exe$' } | Select-Object -First 1
        if ($exe) { return $exe.FullName }
    }
    throw 'Cubism Editor was not found. Use -EditorPath with the installed editor folder or executable.'
}

function Find-LocalPython {
    $paths = @(Get-Command -Name python.exe,python3.exe -CommandType Application -All -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notmatch '\\WindowsApps\\' } | ForEach-Object { $_.Source })
    foreach ($version in '3.12','3.13','3.11') {
        $name = 'Python' + $version.Replace('.', '')
        $paths += @(
            "$env:LOCALAPPDATA\Programs\Python\$name\python.exe"
            "$env:LOCALAPPDATA\Python\pythoncore-$version-64\python.exe"
            "$env:ProgramFiles\$name\python.exe"
        )
    }
    $probe = @'
import sys, sysconfig
try:
    import venv, ensurepip
except ImportError:
    sys.exit(1)
sys.exit(0 if (sys.implementation.name == 'cpython' and (3, 11) <= sys.version_info < (3, 14)
               and sysconfig.get_platform() == 'win-amd64' and not sysconfig.get_config_var('Py_GIL_DISABLED')) else 1)
'@
    foreach ($path in ($paths | Select-Object -Unique)) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { continue }
        try {
            & $path -I -B -c $probe
            if ($LASTEXITCODE -eq 0) { return $path }
        } catch { continue }
    }
}

function Install-PrivatePython {
    # PyPI, https://pypi.org/project/uv/0.10.7/#files. Extract just the verified executable.
    $wheelUrl = 'https://files.pythonhosted.org/packages/e3/1f/74f4d625db838f716a555908d41777b6357bacc141ddef117a01855e5ef9/uv-0.10.7-py3-none-win_amd64.whl'
    $wheelHash = 'ad0d0ddd9f5407ad8699e3b20fe6c18406cd606336743e246b16914801cfd8b0'
    $binaryHash = 'E756C553075D7A6582C885ADFCDDB07F72C79A5C7DC4E6284246EB2537536D27'
    $uv = Join-Path $Cache 'uv-0.10.7.exe'
    if (-not (Test-Path -LiteralPath $uv -PathType Leaf)) {
        $wheel = Join-Path $Cache ([IO.Path]::GetRandomFileName())
        try {
            Invoke-WebRequest -UseBasicParsing -Uri $wheelUrl -OutFile $wheel -TimeoutSec 180
            if ((Get-FileHash -LiteralPath $wheel -Algorithm SHA256).Hash -ne $wheelHash) {
                throw 'Unexpected uv wheel checksum. Installation stopped.'
            }
            Add-Type -AssemblyName System.IO.Compression.FileSystem
            $archive = [System.IO.Compression.ZipFile]::OpenRead($wheel)
            try {
                $entry = $archive.GetEntry('uv-0.10.7.data/scripts/uv.exe')
                [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $uv, $false)
            } finally { $archive.Dispose() }
        } finally {
            if (Test-Path -LiteralPath $wheel) { Remove-Item -LiteralPath $wheel }
        }
    }
    if ((Get-FileHash -LiteralPath $uv -Algorithm SHA256).Hash -ne $binaryHash) {
        throw 'Unexpected uv executable checksum. Use a new trusted cache.'
    }
    $managed = Join-Path $Cache 'python'
    $uvCache = Join-Path $Cache 'uv-cache'
    Write-Host 'Installing private CPython 3.12 for Windows x64...'
    & $uv python install 3.12 --no-config --no-bin --no-registry --no-progress --native-tls --install-dir $managed --cache-dir $uvCache | Out-Host
    if ($LASTEXITCODE -ne 0) { throw 'The private Python download or installation failed.' }
    $folder = Get-ChildItem -LiteralPath $managed -Directory -Filter 'cpython-3.12.*-windows-x86_64-*' |
        Sort-Object Name -Descending | Select-Object -First 1
    if (-not $folder) { throw 'Could not locate the installed x64 CPython runtime.' }
    return Join-Path $folder.FullName 'python.exe'
}

function Install-ImageTools([string] $Python) {
    # Pinned binary wheels for CPython 3.11, 3.12 and 3.13 on Windows x64.
    $requirements = @'
Pillow==12.3.0 \
    --hash=sha256:8e95e1385e4998ae9694eeaa4730ba5457ff61185b3a55e2e7bea0880aef452a \
    --hash=sha256:a2b55dd6b2a4c4b7d87ffa56bdb33fdc5fdb9a462173861a7bc097f17d91cb09 \
    --hash=sha256:1cca606cd25738df4ed873d5ad46bbdb3d83b5cbca291f6b4ff13a4df6b0bbe8
numpy==2.3.5 ; python_version == "3.11" \
    --hash=sha256:a414504bef8945eae5f2d7cb7be2d4af77c5d1cb5e20b296c2c25b61dff2900c
numpy==2.5.5 ; python_version >= "3.12" \
    --hash=sha256:919eb420662b0b4ba34889df503f3d5329775b0c1d5f7e5f5af4fba8315b1e30 \
    --hash=sha256:e0608d1585557b68dcb6a70a41654f7536567960afad79d91752d2863b242b68
psd-tools==1.29.0 \
    --hash=sha256:b1599cfa87c752be7635c059c10d48b82f6dbf9671632d29ec722cf0b1b73782 \
    --hash=sha256:62aabc813024c092e1328b797102231da9cc8195c0b8bfe5812e16f4ad02ecd7 \
    --hash=sha256:ccbcb1a3c0fbb1e4a44c215120fc9654f09c33eb0f85186b945ada922b2e5d25
attrs==26.1.0 --hash=sha256:c647aa4a12dfbad9333ca4e71fe62ddc36f4e63b2d260a37a8b83d2f043ac309
opencv-python-headless==4.14.0.94 --hash=sha256:cbed65415b8f6a9541c705afe3e64795840524d0ff3bc58f507826284a1dc64b
'@
    $probe = @'
import sys
from importlib.metadata import version
try:
    import cv2, numpy
    from PIL import Image
    from psd_tools import PSDImage
    assert sys.prefix != sys.base_prefix and callable(PSDImage.create_pixel_layer)
    assert version('numpy') == ('2.3.5' if sys.version_info[:2] == (3, 11) else '2.5.5')
    assert version('Pillow') == '12.3.0' and version('psd-tools') == '1.29.0'
    assert version('opencv-python-headless') == '4.14.0.94' and version('attrs') == '26.1.0'
except Exception as exc:
    print('Image tools need setup:', type(exc).__name__, str(exc))
    sys.exit(1)
'@
    & $Python -I -B -c $probe
    if ($LASTEXITCODE -eq 0) { return }
    if ($Offline) { throw 'Image tools are missing. Run -Prepare online with the same cache first.' }
    $lock = Join-Path $Cache ([IO.Path]::GetRandomFileName())
    try {
        [IO.File]::WriteAllText($lock, $requirements, [Text.Encoding]::ASCII)
        & $Python -I -B -m pip --isolated --disable-pip-version-check install --index-url https://pypi.org/simple --only-binary=:all: --require-hashes --no-input --no-cache-dir -r $lock
        if ($LASTEXITCODE -ne 0) { throw 'Installing verified Python wheels failed. Check the PyPI connection and retry.' }
    } finally {
        if (Test-Path -LiteralPath $lock) { Remove-Item -LiteralPath $lock }
    }
    & $Python -I -B -c $probe
    if ($LASTEXITCODE -ne 0) { throw 'Image tool imports failed. See the diagnostic above.' }
}

if (-not [Environment]::Is64BitProcess -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
    throw 'Use 64-bit PowerShell on Windows x64.'
}
$entrypoint = Join-Path $PSScriptRoot 'create.py'
if (-not (Test-Path -LiteralPath $entrypoint -PathType Leaf)) { throw 'Missing scripts/create.py. Reinstall the complete skill.' }
if (-not $Cache) { throw 'Supply a trusted cache directory.' }
$Cache = Get-AbsolutePath $Cache
$createArgs = @('--cache', $Cache)
if ($Offline) { $createArgs += '--offline' }
if ($Prepare) {
    if ($Image -or $Plan -or $Out) { throw 'Use -Prepare separately from -Image, -Plan and -Out.' }
    $createArgs += '--prepare'
} else {
    if (-not ($Image -and $Plan -and $Out)) { throw 'Supply -Image, -Plan and -Out, or use -Prepare.' }
    foreach ($inputPath in $Image, $Plan) {
        if (-not (Test-Path -LiteralPath $inputPath -PathType Leaf)) { throw "Missing input file: $inputPath" }
    }
    $createArgs += @('--image', (Get-AbsolutePath $Image), '--plan', (Get-AbsolutePath $Plan), '--out', (Get-AbsolutePath $Out))
}

$editor = Find-CubismEditor
Write-Host "Cubism Editor: $editor"
# The numeric version resource may identify the launcher instead of Cubism.
$editorVersion = (Get-Item -LiteralPath $editor).VersionInfo.ProductVersion
if ($editorVersion -match '^(\d+\.\d+)' -and [version]$Matches[1] -lt [version]'5.3') {
    Write-Warning 'Generated projects target Cubism Editor 5.3. This installation may not open them.'
}
$venv = Join-Path $Cache 'venv'
$python = Join-Path $venv 'Scripts\python.exe'
$original = @{}
try {
    # Limit changes to this invocation. Do not inherit download mirror or insecure-host overrides.
    foreach ($key in 'PIP_CONFIG_FILE','CUBISM_EDITOR_PATH','CUBISM_CORE_JS','UV_PYTHON_INSTALL_MIRROR',
             'UV_PYTHON_DOWNLOADS_JSON_URL','UV_INSECURE_HOST','UV_CONFIG_FILE','UV_PYTHON_INSTALL_DIR') {
        $original[$key] = [Environment]::GetEnvironmentVariable($key)
        Remove-Item -LiteralPath "Env:$key" -ErrorAction SilentlyContinue
    }
    $env:PIP_CONFIG_FILE = 'nul'
    $env:CUBISM_EDITOR_PATH = $editor
    # Core is executable JS. Only use a path explicitly trusted by the caller.
    $core = $original['CUBISM_CORE_JS']
    if ($core -and $core.EndsWith('.js', [StringComparison]::OrdinalIgnoreCase) -and (Test-Path -LiteralPath $core -PathType Leaf)) {
        $env:CUBISM_CORE_JS = Get-AbsolutePath $core
    } else {
        $candidate = Get-ChildItem -Path "$env:ProgramFiles\*Cubism*SDK*Web*\Core\live2dcubismcore.min.js" -File -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($candidate) { Write-Host "Optional Core found. Verify its origin before setting CUBISM_CORE_JS to $($candidate.FullName)" }
    }
    if (-not $env:CUBISM_CORE_JS -or -not (Get-Command node.exe -CommandType Application -ErrorAction SilentlyContinue)) {
        Write-Host 'Optional Core preview needs Node.js and a trusted CUBISM_CORE_JS. Creation is available without it.'
    }

    if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
        if ($Offline) { throw 'No prepared environment in this cache. Run -Prepare online first.' }
        [void][IO.Directory]::CreateDirectory($Cache)
        $base = Find-LocalPython
        if (-not $base) { $base = Install-PrivatePython }
        Write-Host "Creating an isolated environment from $base"
        & $base -I -B -m venv $venv
        if ($LASTEXITCODE -ne 0) { throw 'Could not create a Python virtual environment. Check cache access and free space.' }
    }
    if (-not (Test-Path -LiteralPath (Join-Path $venv 'pyvenv.cfg') -PathType Leaf)) {
        throw 'Invalid cached Python environment. Choose a new trusted cache.'
    }
    Install-ImageTools $python
    & $python -E -s -X utf8 -B $entrypoint @createArgs
    if ($LASTEXITCODE -ne 0) { throw "Live2D creation pipeline returned exit code $LASTEXITCODE." }
} finally {
    foreach ($key in $original.Keys) {
        if ($null -eq $original[$key]) {
            Remove-Item -LiteralPath "Env:$key" -ErrorAction SilentlyContinue
        } else {
            [Environment]::SetEnvironmentVariable($key, $original[$key])
        }
    }
}
