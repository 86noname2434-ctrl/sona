$ErrorActionPreference = "Stop"
$Root = "C:\Users\nubik\.gemini\antigravity\scratch\sona"
$Tools = Join-Path $Root "tools"
New-Item -ItemType Directory -Force -Path $Tools | Out-Null

[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

# 1. Portable JDK 17 (Adoptium Temurin)
$JdkDir = Join-Path $Tools "jdk-17"
if (-not (Test-Path (Join-Path $JdkDir "bin\java.exe"))) {
    Write-Host "[1/5] Downloading OpenJDK 17..."
    $JdkZip = Join-Path $Tools "jdk17.zip"
    Invoke-WebRequest -Uri "https://api.adoptium.net/v3/binary/latest/17/ga/windows/x64/jdk/hotspot/normal/eclipse" -OutFile $JdkZip
    $JdkTmp = Join-Path $Tools "jdk_tmp"
    if (Test-Path $JdkTmp) { Remove-Item -Recurse -Force $JdkTmp }
    Expand-Archive -Path $JdkZip -DestinationPath $JdkTmp -Force
    $Inner = Get-ChildItem $JdkTmp | Select-Object -First 1
    if (Test-Path $JdkDir) { Remove-Item -Recurse -Force $JdkDir }
    Move-Item $Inner.FullName $JdkDir
    Remove-Item -Recurse -Force $JdkTmp, $JdkZip
}

# 2. Gradle 8.7
$GradleDir = Join-Path $Tools "gradle-8.7"
if (-not (Test-Path (Join-Path $GradleDir "bin\gradle.bat"))) {
    Write-Host "[2/5] Downloading Gradle 8.7..."
    $GradleZip = Join-Path $Tools "gradle.zip"
    Invoke-WebRequest -Uri "https://services.gradle.org/distributions/gradle-8.7-bin.zip" -OutFile $GradleZip
    Expand-Archive -Path $GradleZip -DestinationPath $Tools -Force
    Remove-Item -Force $GradleZip
}

# 3. Android Command-Line Tools
$SdkDir = Join-Path $Tools "android-sdk"
$CmdLatest = Join-Path $SdkDir "cmdline-tools\latest"
if (-not (Test-Path (Join-Path $CmdLatest "bin\sdkmanager.bat"))) {
    Write-Host "[3/5] Downloading Android SDK Command-Line Tools..."
    $CmdZip = Join-Path $Tools "cmdtools.zip"
    Invoke-WebRequest -Uri "https://dl.google.com/android/repository/commandlinetools-win-11076708_latest.zip" -OutFile $CmdZip
    $CmdTmp = Join-Path $Tools "cmd_tmp"
    if (Test-Path $CmdTmp) { Remove-Item -Recurse -Force $CmdTmp }
    Expand-Archive -Path $CmdZip -DestinationPath $CmdTmp -Force
    New-Item -ItemType Directory -Force -Path (Join-Path $SdkDir "cmdline-tools") | Out-Null
    if (Test-Path $CmdLatest) { Remove-Item -Recurse -Force $CmdLatest }
    Move-Item (Join-Path $CmdTmp "cmdline-tools") $CmdLatest
    Remove-Item -Recurse -Force $CmdTmp, $CmdZip
}

$env:JAVA_HOME = $JdkDir
$env:ANDROID_HOME = $SdkDir
$env:ANDROID_SDK_ROOT = $SdkDir
$env:PATH = "$JdkDir\bin;$GradleDir\bin;$CmdLatest\bin;$env:PATH"

# 4. Install Android 34 Platform & Build-Tools
Write-Host "[4/5] Installing Android SDK Platform 34 & Build-Tools..."
$SdkManager = Join-Path $CmdLatest "bin\sdkmanager.bat"
cmd /c "echo y| `"$SdkManager`" --sdk_root=`"$SdkDir`" `"platforms;android-34`" `"build-tools;34.0.0`" `"platform-tools`""
1..10 | ForEach-Object { "y" } | & $SdkManager --sdk_root="$SdkDir" --licenses | Out-Null

# Write local.properties for Gradle
$EscapedSdk = $SdkDir -replace "\\", "\\"
Set-Content -Path (Join-Path $Root "android\local.properties") -Value "sdk.dir=$EscapedSdk" -Encoding ASCII

# 5. Build Sona.apk
Write-Host "[5/5] Building Sona.apk..."
Push-Location (Join-Path $Root "android")
& (Join-Path $GradleDir "bin\gradle.bat") assembleDebug --no-daemon
Pop-Location

$ApkSrc = Join-Path $Root "android\app\build\outputs\apk\debug\app-debug.apk"
$ApkDest = Join-Path $Root "static\Sona.apk"
if (Test-Path $ApkSrc) {
    Copy-Item -Path $ApkSrc -Destination $ApkDest -Force
    Write-Host "SUCCESS: Built $ApkDest"
} else {
    throw "APK build failed: $ApkSrc not found"
}
