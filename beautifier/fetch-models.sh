#!/bin/sh
# Download the MediaPipe bundle, wasm and models into vendor/ so the page needs no CDN.
# Every file is pinned to a version and a SHA-256; a mismatch fails the whole fetch
# rather than serving a file nobody checked. Safe to rerun: verified files are kept.
set -eu

cd "$(dirname "$0")"
OUT=vendor
JS=https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.18
MODELS=https://storage.googleapis.com/mediapipe-models

# path under vendor/ | source URL | sha256
FILES="
vision_bundle.mjs|$JS/vision_bundle.mjs|92ba6016fd0fc8bbce237086dec6212f72a03b06d0a5ecfdc71ddc724ccdbabb
wasm/vision_wasm_internal.js|$JS/wasm/vision_wasm_internal.js|2b120e1c7272905719f7893e5f09e033ead468b46b510e6b490d93e3d94ec69c
wasm/vision_wasm_internal.wasm|$JS/wasm/vision_wasm_internal.wasm|35d67ac01df034a04a38cb0533d6438595bcc65c485aed61dd47c86c6c3839cd
wasm/vision_wasm_nosimd_internal.js|$JS/wasm/vision_wasm_nosimd_internal.js|d206ba4e27c42a5863b4001c6d9366345f4507979cd6efd087a149ef7781ccd3
wasm/vision_wasm_nosimd_internal.wasm|$JS/wasm/vision_wasm_nosimd_internal.wasm|17c2bff095305fcae98faa0817cbf72f13df9baf76f2067992a8624ef54d18cb
face_landmarker.task|$MODELS/face_landmarker/face_landmarker/float16/1/face_landmarker.task|64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff
selfie_multiclass_256x256.tflite|$MODELS/image_segmenter/selfie_multiclass_256x256/float32/1/selfie_multiclass_256x256.tflite|c6748b1253a99067ef71f7e26ca71096cd449baefa8f101900ea23016507e0e0
"

sha() { sha256sum "$1" | cut -d' ' -f1; }

echo "$FILES" | while IFS='|' read -r path url want; do
  [ -n "$path" ] || continue
  dest="$OUT/$path"

  if [ -f "$dest" ] && [ "$(sha "$dest")" = "$want" ]; then
    echo "ok       $path"
    continue
  fi

  mkdir -p "$(dirname "$dest")"
  curl -fsSL --retry 3 -o "$dest.part" "$url"
  got="$(sha "$dest.part")"

  if [ "$got" != "$want" ]; then
    rm -f "$dest.part"
    echo "MISMATCH $path: expected $want, got $got" >&2
    exit 1
  fi

  mv "$dest.part" "$dest"
  echo "fetched  $path"
done
