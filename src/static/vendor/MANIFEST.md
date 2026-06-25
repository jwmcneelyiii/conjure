# Vendored frontend libraries

All third-party JS/CSS that runs in Conjure's browsers ships from this
directory. We do NOT load these at runtime from public CDNs anymore — a
CDN compromise would otherwise inject malicious code into every tenant
at once (cf. Polyfill.io 2024, npm shai-hulud 2024).

To update one of these:

1. Decide the new version deliberately. Read the changelog.
2. `curl -sSL --fail -o <new-filename> <upstream-url>` into this directory.
3. Update the reference in `src/static/index.html`, `admin.html`,
   `public.html`, and any iframe shell strings in
   `src/conjure/router.py`.
4. Update the version + SHA-256 entry below.
5. Delete the old file.
6. Test the page that loads it before pushing.

`SHA-256` is recorded for forensic / reproducibility purposes. If
upstream ever changes their archive of an old version (which they
shouldn't), this lets us notice.

| File | Version | Source | SHA-256 |
|---|---|---|---|
| `react-18.3.1.min.js` | 18.3.1 (production) | `unpkg.com/react@18.3.1/umd/react.production.min.js` | `d949f1c3687aedadcedac85261865f29b17cd273997e7f6b2bfc53b2f9d4c4dd` |
| `react-dom-18.3.1.min.js` | 18.3.1 (production) | `unpkg.com/react-dom@18.3.1/umd/react-dom.production.min.js` | `35f4f974f4b2bcd44da73963347f8952e341f83909e4498227d4e26b98f66f0d` |
| `prop-types-15.8.1.min.js` | 15.8.1 | `unpkg.com/prop-types@15.8.1/prop-types.min.js` | `e653471aba824786aee5dce1bcb5a86ed30c8518d346d2ace0460a5633a9cbdb` |
| `recharts-2.15.4.js` | 2.15.4 | `unpkg.com/recharts@2.15.4/umd/Recharts.js` | `7eaf8c65bba4d3b6847bd00011c359605b528b5cb12e13fce09180bfa7bd456f` |
| `quill-2.0.2.js` | 2.0.2 | `cdn.jsdelivr.net/npm/quill@2.0.2/dist/quill.js` | `e6aeee50e3a5afcf08a39621424de581872807f3f7fb9030ab595fd2b45aefe6` |
| `quill-2.0.2.snow.css` | 2.0.2 | `cdn.jsdelivr.net/npm/quill@2.0.2/dist/quill.snow.css` | `6005ac521f488a6adec4f1ac36e8ee8bd4985aa9ebd14ad7084270f1b64282d7` |
| `babel-standalone-7.25.6.min.js` | 7.25.6 | `unpkg.com/@babel/standalone@7.25.6/babel.min.js` | `692d01d309ec6830722df135ea1e0c0c23f57d015c732b1dd5858e715fa06c1a` |
| `qrcode-generator-1.4.4.js` | 1.4.4 | `unpkg.com/qrcode-generator@1.4.4/qrcode.js` | `18ae399f81182bc9de916e9c77b195df20cc58d6f2d55a62b085a299f1bf1780` |
| `tailwind-3.4.19.css` | 3.4.19 (kitchen-sink build) | `tools/tailwind/` — see below | `c5dd96531f7228fcd4e776aa7e26b9e60d5ee575308ce800dd98a131884b109f` |
| `leaflet-1.9.4.js` | 1.9.4 | `unpkg.com/leaflet@1.9.4/dist/leaflet.js` | `db49d009c841f5ca34a888c96511ae936fd9f5533e90d8b2c4d57596f4e5641a` |
| `leaflet-1.9.4.css` | 1.9.4 (patched) | `unpkg.com/leaflet@1.9.4/dist/leaflet.css` | `db588b86b5565264a776df14cad96f750f8aeff967b715b143e4767e241116c3` |
| `leaflet-images/layers.png` | 1.9.4 | `unpkg.com/leaflet@1.9.4/dist/images/layers.png` | `1dbbe9d028e292f36fcba8f8b3a28d5e8932754fc2215b9ac69e4cdecf5107c6` |
| `leaflet-images/layers-2x.png` | 1.9.4 | `unpkg.com/leaflet@1.9.4/dist/images/layers-2x.png` | `066daca850d8ffbef007af00b06eac0015728dee279c51f3cb6c716df7c42edf` |
| `leaflet-images/marker-icon.png` | 1.9.4 | `unpkg.com/leaflet@1.9.4/dist/images/marker-icon.png` | `574c3a5cca85f4114085b6841596d62f00d7c892c7b03f28cbfa301deb1dc437` |
| `leaflet-images/marker-icon-2x.png` | 1.9.4 | `unpkg.com/leaflet@1.9.4/dist/images/marker-icon-2x.png` | `00179c4c1ee830d3a108412ae0d294f55776cfeb085c60129a39aa6fc4ae2528` |
| `leaflet-images/marker-shadow.png` | 1.9.4 | `unpkg.com/leaflet@1.9.4/dist/images/marker-shadow.png` | `264f5c640339f042dd729062cfc04c17f8ea0f29882b538e3848ed8f10edb4da` |
| `marked-14.1.3.min.js` | 14.1.3 | `unpkg.com/marked@14.1.3/marked.min.js` | `1092c3ce33dd737edd02e780263f1476bf18278d81817af6403df6840f8034ab` |

## Leaflet CSS patch

`leaflet-1.9.4.css` was modified after download: every `url(images/…)`
reference was rewritten to `url(leaflet-images/…)`. Upstream Leaflet
expects an `images/` sibling directory next to the CSS, but a generic
`vendor/images/` would collide with future libraries. The recorded
SHA-256 reflects the patched file we serve.

Leaflet's `.leaflet-default-icon-path` class is the runtime hook the JS
uses to autodetect marker image paths (`L.Icon.Default._detectIconPath`
reads its CSS `background-image`). The rewrite keeps that mechanism
working — the default-icon-path rule still points at
`leaflet-images/marker-icon.png`.

## Tailwind kitchen-sink build

Tailwind is the one library that can't be downloaded prebuilt — its
output depends on which utility classes you intend to use. Because
AI-generated page code can use any utility class at runtime, we build a
superset CSS containing the full Tailwind v3 utility surface (with
common responsive/state variants) and ship that as a static file.

The build inputs (config + class-name enumerator) live in
`tools/tailwind/`. To rebuild:

```
cd tools/tailwind
./build.sh
```

This swap replaced a runtime dependency on `cdn.tailwindcss.com`, closing
the supply-chain risk. (`'unsafe-eval'` is still required in the iframe
CSP because the page runtime instantiates AI-generated code via
`new Function`. That's separate from Tailwind.)
