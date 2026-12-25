#!/usr/bin/env bash
# Fallback build of this dependency-free app using installed SDK + Gradle Kotlin compiler.
# Requires JDK, Gradle 8.9 distribution, Android API 35 + build-tools 35.0.0.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${ANDROID_HOME:?Set ANDROID_HOME to SDK directory}"
: "${GRADLE_HOME:?Set GRADLE_HOME to extracted Gradle 8.9 directory}"
BT="${BUILD_TOOLS:-$ANDROID_HOME/build-tools/35.0.0}"
LIB="$GRADLE_HOME/lib"
ANDROID="$ANDROID_HOME/platforms/android-35/android.jar"
OUT="$PWD/build/direct"
mkdir -p "$OUT/classes" "$OUT/dex"
rm -rf "$OUT/classes" "$OUT/dex"; mkdir -p "$OUT/classes" "$OUT/dex"
java -cp "$LIB/*" org.jetbrains.kotlin.cli.jvm.K2JVMCompiler -no-stdlib -no-reflect -jvm-target 17 -classpath "$ANDROID:$LIB/kotlin-stdlib-1.9.23.jar" -d "$OUT/classes" $(find app/src/main/java -name '*.kt')
rm -f "$OUT/classes.jar"
(cd "$OUT/classes" && zip -q -r "$OUT/classes.jar" .)
"$BT/d8" --min-api 29 --lib "$ANDROID" --output "$OUT/dex" "$OUT/classes.jar" "$LIB/kotlin-stdlib-1.9.23.jar"
sed 's/<manifest /<manifest package="ie.sailing.racelogger" /' app/src/main/AndroidManifest.xml > "$OUT/AndroidManifest.xml"
"$BT/aapt2" link -I "$ANDROID" --manifest "$OUT/AndroidManifest.xml" --min-sdk-version 29 --target-sdk-version 35 --version-code 4 --version-name 0.1.3-alpha -o "$OUT/unsigned.apk"
(cd "$OUT/dex" && zip -q -j "$OUT/unsigned.apk" classes*.dex)
"$BT/zipalign" -f -p 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"
KEY="${DEBUG_KEYSTORE:-$HOME/.android/debug.keystore}"
if [[ ! -f "$KEY" ]]; then mkdir -p "$(dirname "$KEY")"; keytool -genkeypair -keystore "$KEY" -storepass android -keypass android -alias androiddebugkey -dname "CN=Android Debug,O=Android,C=US" -keyalg RSA -keysize 2048 -validity 10000; fi
"$BT/apksigner" sign --ks "$KEY" --ks-key-alias androiddebugkey --ks-pass pass:android --key-pass pass:android --out "$OUT/sailing-race-logger-0.1.3-alpha.apk" "$OUT/aligned.apk"
"$BT/apksigner" verify --verbose "$OUT/sailing-race-logger-0.1.3-alpha.apk"
"$BT/aapt" dump badging "$OUT/sailing-race-logger-0.1.3-alpha.apk" | head -15
