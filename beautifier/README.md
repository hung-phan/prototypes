# beautifier

Real-time makeup and hair colour on a webcam, entirely in the browser. MediaPipe's
FaceLandmarker (478 landmarks) tracks the face; the makeup is drawn on a canvas over the
video. Frames never leave the browser - there is no backend and no account.

The whole app is `index.html`, with no build step.

## Run it

The camera needs a secure context, so the page has to be served - opening the file
directly gives a black box. Serve on loopback only:

```sh
npm run serve        # python3 -m http.server 8777 --bind 127.0.0.1
```

Open <http://127.0.0.1:8777> and allow the camera. On a remote devbox, reach it from the
machine with the webcam through a tunnel rather than binding wider:

```sh
ssh -L 8777:127.0.0.1:8777 <devbox>
```

No camera? `?photo=/fixtures/face1.jpg` runs the full pipeline on a still image.

The first load pulls about 4 MB of face model from Google's CDN, then a 16 MB hair
segmenter in the background, so it needs internet. Makeup appears as soon as the face
model is ready; the segmenter only sharpens the skin at the hairline once it lands.

To run with no CDN at all, fetch the pinned files once:

```sh
./fetch-models.sh      # 38 MB into vendor/ (gitignored); each file checked by SHA-256
```

The page uses `vendor/` whenever it is there, and says "loading model (local)" while it
starts; `?cdn` forces the CDN anyway. Nothing is committed: the bundle, wasm and models
are Google's, about 38 MB, and pinning them by version and checksum gives the same
reproducibility without putting binaries in the repo. A checksum mismatch fails the
fetch and leaves no file behind. Chrome works best; Safari older
than 18 skips the colour grade.

## Using it

- **Style buttons** apply a whole look. **Compare**, or holding space, shows the bare face.
- The right-hand panel is every product on its own: tick to toggle, click the swatch to
  recolour, drag for strength.
- **Overall** scales the whole look at once. **Save photo** downloads a PNG, mirrored to
  match the preview.

## How it is built

`PRODUCTS` is a table, one entry per product with a `draw()`, painted in table order:
skin/base (blur smoothing plus a soft-light tint), contour, blush, highlighter,
eyeshadow, eyeliner, mascara, brows, lipstick (an even-odd ring, so the teeth stay
clean), gloss, and hair colour.

Hair uses a second model, the `selfie_multiclass_256x256` segmenter. It loads in the
background the first time hair colour, skin/base or blush is on - which is every style -
runs every third frame, and tints with the `color` blend so the strands survive.

`STYLES` is eight presets - natural, noir, cyberpunk, golden, kbeauty, vampire, y2k,
bollywood. Each is a CSS colour grade plus a `[color, alpha]` per product. A new style
is one row.

Decisions that look odd and are deliberate:

- **Landmarks are smoothed adaptively.** Raw landmarks jitter a pixel or two a frame,
  which makes makeup shimmer. `stabilize()` smooths hard when the face is still and
  follows quickly when it moves, so there is no lag.
- **Pigments paint `source-over`, not `multiply`.** Multiply only darkens, so gold and
  pastel shades disappeared.
- **Eyeshadow is pushed onto the lid.** Stroking the lash line centred the band on the
  eye, covering the eyeball; `lidBand()` moves it off the lash line.
- **The face oval is extended upward.** MediaPipe's mesh stops at the brows, so
  `ovalPath()` lifts the oval along the face's own up-axis - so it survives head tilt -
  and tapers to nothing at the brow line.
- **Skin/base is feathered, not clipped.** On a 3/4 view the mesh's oval sits inside
  the visible far cheek rather than on its silhouette, so a hard clip drew a straight
  line down it. The effect is built offscreen and masked with a blurred face shape;
  the eye, brow and lip holes are cut with a much tighter blur, because the wide one
  half-fills them.
- **Skin stays off the hair.** The forehead extension reaches past the hairline, and
  13-14% of the pixels skin changed were fringe on both fixtures. The hair mask is cut
  out of the skin effect, which brings that to about 3%; the rest is the soft edge of a
  256-pixel mask scaled up. It is why skin now loads the segmenter too: 16 MB more on
  first use, in exchange for not tinting anyone's fringe.
- **Blush stops at the silhouette.** On a 3/4 view the far cheek's blob ran past the
  face onto the background. The segmenter's face-skin class is the real edge, so blush
  is masked to it: blush-changed background pixels beside the far cheek fell from
  10,083 to 663 on the 3/4 fixture. The face oval could not do this job - it sits inside
  the visible far cheek, which is the problem the skin feather had to work around.
- **Timestamps are forced to increase strictly**, which MediaPipe requires.

## Checking it

The fixtures are StyleGAN2 synthetic faces, not real people - each carries the
generator's watermark. With the folder served (`npm run serve`):

```sh
npm install && npx playwright install chromium
npm run shot           # all 8 styles on face1; fails on any page error
FACE=face2 npm run shot
EXPECT_LOCAL=1 npm run shot   # also fails if any request leaves loopback
CDN=1 npm run shot     # force the CDN path even with vendor/ present
npm run diag           # each product alone at full strength; fails on a no-op
npm run probe -- 4     # paints one product bright green to show where it lands
npm run edge           # how hard the skin/base edge is, on the 3/4 view by default
```

Each script waits for the face and then for the page's `data-mask="ready"`, set when
the hair segmenter produces its first mask, rather than sleeping a fixed time.

CI fetches `vendor/` (cached on the script's hash), renders face1 offline with
`EXPECT_LOCAL=1`, renders face2 through the CDN so both paths stay covered, and runs
`diag`.

Verified headless: all eight styles render on both fixtures with no page errors,
including the 3/4 view, and every product changes pixels when used alone - from 0.12%
for gloss to about 29% for skin. **Not verified:** a real webcam, and real frame rates -
headless CPU gives 2-4 fps, which means nothing. The feathered skin costs an extra
full-frame offscreen copy per face per frame; whether that matters is a webcam
question.

## Open

- Two fixture faces is thin coverage. More face shapes and skin tones would test
  placement and the skin tint properly.
