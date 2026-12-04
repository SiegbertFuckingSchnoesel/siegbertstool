#!/bin/sh
# build.sh — KFZ-Werkstatt-App: APK ohne Gradle (aapt + javac + d8 + zipalign + apksigner).
# Läuft nativ auf rpi8g (aarch64). Keystore+Passwort außerhalb des Repos in ~/pki.
#   ./build.sh [out.apk]
set -e
cd "$(dirname "$0")"

BT="${BT:-$HOME/android-sdk/build-tools/34.0.0}"
D8JAR="$BT/lib/d8.jar"
PLAT="${PLAT:-$HOME/android-sdk/platforms/android-34/android.jar}"
KS="${KS:-$HOME/pki/kfz-app.keystore}"
KSPASS_FILE="${KSPASS_FILE:-$HOME/pki/kfz-app.keystore.pass}"
OUT="${1:-dist/siegbrtstool.apk}"

[ -f "$PLAT" ] || { echo "android.jar fehlt: $PLAT"; exit 1; }
[ -f "$D8JAR" ] || { echo "d8.jar fehlt: $D8JAR"; exit 1; }
if [ ! -f "$KS" ]; then
  echo "Erzeuge Signatur-Keystore $KS (einmalig) …"
  mkdir -p "$(dirname "$KS")"
  openssl rand -base64 18 > "$KSPASS_FILE"; chmod 600 "$KSPASS_FILE"
  keytool -genkeypair -keystore "$KS" -storepass "$(cat "$KSPASS_FILE")" \
    -keyalg RSA -keysize 2048 -validity 10950 -alias kfz \
    -dname "CN=SIEGBRTST00L,O=bgbrthr,C=DE" >/dev/null 2>&1
fi
KSPASS="$(cat "$KSPASS_FILE")"

WORK=build
rm -rf "$WORK" dist; mkdir -p "$WORK/gen" "$WORK/classes" "$WORK/dex" dist

echo "[1/6] aapt package (res+assets+manifest) …"
aapt package -f -M AndroidManifest.xml -S res -A assets -I "$PLAT" \
  -0 arsc -J "$WORK/gen" -F "$WORK/app.unsigned.apk"

echo "[2/6] javac …"
javac --release 11 -nowarn -classpath "$PLAT" \
  -d "$WORK/classes" $(find "$WORK/gen" -name '*.java') $(find java -name '*.java')

echo "[3/6] d8 …"
java -cp "$D8JAR" com.android.tools.r8.D8 --release --lib "$PLAT" --min-api 26 \
  --output "$WORK/dex" $(find "$WORK/classes" -name '*.class')

cd "$WORK"
cp app.unsigned.apk app.unaligned.apk
cd dex && aapt add ../app.unaligned.apk classes.dex >/dev/null && cd ..

echo "[4/6] zipalign …"
zipalign -f 4 app.unaligned.apk app.aligned.apk

echo "[5/6] apksigner …"
apksigner sign --ks "$KS" --ks-pass "pass:$KSPASS" \
  --ks-key-alias kfz --key-pass "pass:$KSPASS" \
  --out "../$OUT" app.aligned.apk

echo "[6/6] Verifikation …"
cd ..
apksigner verify --print-certs "$OUT" | head -4
ls -lh "$OUT"
echo "OK: $OUT"
