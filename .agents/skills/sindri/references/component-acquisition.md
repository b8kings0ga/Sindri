# Electronic component acquisition

Use this workflow only after a hard-constraint Asset search returns
`acquisition_required`. The central package is the reusable result; a web page,
download URL, or product-local copy is never the product dependency.

## Acquire in this order

1. Freeze the engineering requirement: category, interfaces, voltage/current,
   package, temperature, required pins and maximum mechanical envelope. Resolve
   the physical subject level as one of `bare-ic`, `radio-module`,
   `development-board`, or `complete-controller`. Use the user's reference image
   and visible connectors, buttons, antennas, headers and board labels as the
   decisive evidence. Do not interpret colloquial "chip" as `bare-ic` when the
   requested object is visibly a module or development board.
2. Search the local catalog. Stop if a compatible version already exists.
3. Identify an exact manufacturer and MPN. Prefer the manufacturer's product
   page, datasheet and product image. Do not infer an exact MPN from visual
   similarity. When one ordering code spans multiple PCB revisions, identify
   the represented revision separately and require visible revision evidence
   such as a PCB revision mark, changed connector, or revision-specific
   silkscreen. Reject a cleaner image of the wrong revision.
4. Inspect the page and select the image role required by the product. Page
   metadata such as `og:image` and `twitter:image` is only a discovery hint,
   never acceptance evidence. For ICs
   used in wiring or touchpoint views, require an orthographic top view with a
   visible pin-1 orientation mark. Reject perspective pairs, package-family
   montages, bottom views, logos, banners, evaluation kits and unrelated
   diagrams even when they mention the correct MPN. Prefer a direct HTTPS top
   image. When the manufacturer exposes only perspective marketing imagery,
   derive a deterministic `package-top-view` from the manufacturer's package
   dimensions and pin-count documentation and record it as
   `manufacturer-package-data-derived`; never describe that render as a photo.
   For a radio module or development board used in a wiring/touchpoint view,
   require a real, exact-product front/top photograph with the whole PCB,
   connector edges, headers and button/connector positions visible. Reject a
   bare-chip image, module-only crop, enclosure photo, angled lifestyle image,
   rear view, family montage or generated package render for that board-level
   role.
   Run `asset parse-page <page-url> --match <product-fragment>` to reuse the
   component module's JSON-LD/gallery/srcset parser. Treat its dimensions,
   MIME type, source origins and hashes as discovery evidence, not semantic
   acceptance.
5. Download the candidate to a temporary path, inspect the actual pixels, and
   classify its subject as `exact`, `family`, or `unrelated`; classify its
   subject level as `bare-ic`, `radio-module`, `development-board`, or
   `complete-controller`; classify its role
   as `product`, `package`, `diagram`, `banner`, or `scene`; and record its view
   as `orthographic-top`, `perspective`, `bottom`, or `unknown`. Accept only an
   `exact` product/package image with the required view. A family image may be
   retained as research evidence but must not become an exact-MPN appearance.
6. Write a source specification in a temporary or project input directory.
   Run acquisition through Sindri, validate the entire catalog, inspect the new
   package, then delete temporary discovery files that are not product inputs.
7. Lock the exact `assetId@revision` in the product electronics Asset lock and
   regenerate. Never hotlink the image from the Viewer.

```bash
npm run sindri -- asset search '{"category":"motor-driver","package":"TQFP48","interfaces":["spi"],"minimum":{"voltage_v":24}}'
npm run sindri -- asset parse-page https://manufacturer.example/products/part-number --match part-number
npm run sindri -- asset acquire path/to/source-spec.json
npm run sindri -- asset validate
npm run sindri -- asset show manufacturer.part-number@1.0.0
npm run sindri -- generate <project-slug>
```

## Source specification

Use semantic revisions. Never overwrite an existing revision. Use
`SELECTED_UNVERIFIED` unless the engineering data and provenance satisfy the
repository's verification requirements.

```json
{
  "asset_id": "manufacturer.part-number",
  "revision": "1.0.0",
  "manufacturer": "Manufacturer",
  "manufacturer_slug": "manufacturer",
  "mpn": "PART-NUMBER",
  "mpn_slug": "part-number",
  "category": "motor-driver",
  "package": "TQFP48",
  "lifecycle": "active",
  "status": "SELECTED_UNVERIFIED",
  "description": "Exact component description",
  "capabilities": {
    "interfaces": ["spi"],
    "voltage_v": 24
  },
  "mechanical": {
    "envelope_mm": [9, 9, 1.6]
  },
  "source": {
    "page_url": "https://manufacturer.example/products/part-number",
    "url": "https://manufacturer.example/media/exact-part-number-top.png",
    "type": "manufacturer-product-image",
    "redistribution": "local-only",
    "selection": {
      "subject_match": "exact",
      "subject_level": "bare-ic",
      "image_role": "product",
      "view": "orthographic-top",
      "review": "pixel-inspected"
    }
  },
  "pin_map": {
    "coordinate_status": "VISUAL_SUGGESTION",
    "electrical_status": "UNVERIFIED",
    "pins": []
  },
  "procurement": [
    {
      "supplier": "Manufacturer",
      "url": "https://manufacturer.example/products/part-number"
    }
  ]
}
```

Use `acquire_image_from_page` only for temporary candidate discovery and never
for a central Asset acquisition. For a confirmed direct image, set
`"url": "https://.../product-image.jpg"`, retain `page_url` as provenance, and
include the reviewed `selection` fields shown above.
Use a repository-relative `local_file` only for an authorized local migration.
Optional repository-relative inputs are `symbol_file`, `footprint_file`, and
`model_file`.

For a manufacturer-data-derived IC top view, retain the official product page
and declare the view explicitly:

```json
{
  "source": {
    "page_url": "https://manufacturer.example/products/exact-mpn",
    "type": "manufacturer-package-data-derived",
    "redistribution": "local-only"
  },
  "render": {
    "mode": "package-top-view",
    "view": "orthographic-top",
    "body_mm": [7, 7],
    "pin_count": 48,
    "package_family": "TQFP"
  }
}
```

## Image and source rules

- Allow only credential-free HTTPS. Reject private-network targets, unsafe
  redirects, unsupported MIME types and oversized resources.
- Let the component Asset tool perform EXIF orientation, conservative edge
  crop, size limiting and lossless WebP conversion. Do not preprocess a second
  product-local copy.
- Preserve source page, final resource URL, retrieval time, media type,
  redistribution status, original hash and derived hash in `sources.json`.
- Mark ordinary web imagery `local-only` unless redistribution rights are
  explicitly known. Do not claim that availability on a public page grants a
  redistribution license.
- If automatic page discovery selects the wrong subject, do not install it.
  Find a direct exact image or leave the component `MISSING_ASSET`.
- Do not accept a candidate merely because it is the first large image, an Open
  Graph preview, or hosted on the manufacturer's domain. Exact page identity
  and pixel-level subject/role inspection are both required.
- Treat PCB revision as part of exact subject identity even when the MPN or
  ordering code did not change. Cross-check visible revision markers against
  authoritative revision notes; record the marker in selection evidence.
- Prefer structured manufacturer `Product.image` or product-gallery evidence
  over social metadata. Treat filenames containing `banner`, `hero`, `feature`,
  `application`, `advert`, `scene`, `logo`, or `family` as rejection signals
  until pixel inspection proves otherwise.
- After `asset acquire`, open the installed `appearance.webp` and compare it to
  the exact MPN, requested image role and declared view before accepting the
  revision. Catalog/hash validation alone does not establish semantic accuracy.
- Never use a perspective image for pin-coordinate calibration. IC appearances
  used by the Viewer must expose `appearance_view: orthographic-top`; inspect
  the installed WebP before changing any product lock.
- For board-level Assets, prefer a near-orthographic front/top photograph on a
  plain background. Require enough resolution to distinguish the PCB outline,
  USB/power connectors, buttons, antenna end and header/pad positions. Do not
  synthesize a board photograph from package dimensions.
- Make the inspected `orthographic-top` or `orthographic-front` board photograph
  the primary `appearance.webp`. When an exact manufacturer isometric image is
  also available, declare it under `source.additional_views` with a stable name;
  acquisition preserves it as `appearance-<name>.webp`, including its own source
  URL, original/derived hashes, role and view. Do not substitute an isometric
  image for the primary view.
- An official annotated top photograph is acceptable when no clean official top
  photograph exists, but record the annotation in selection evidence and never
  describe it as a clean product-only image.

## Pins and touchpoints

Treat picture coordinates and electrical identity as separate evidence:

- A visual model may propose normalized `x`/`y` coordinates only. Keep
  `coordinate_status` as `VISUAL_SUGGESTION` until a human aligns the image.
- Name or number electrical pins only from a datasheet, verified KiCad symbol,
  Wokwi definition or equivalent authoritative source. Otherwise keep
  `electrical_status` as `UNVERIFIED`.
- Use Viewer calibration or `asset calibrate` to create a new immutable
  revision. Require the original appearance SHA-256 and every existing pin.
- Human calibration proves image alignment, not electrical correctness.

## Refresh and product integration

Use `asset refresh <exact-ref> <source-spec.json>` to create a new revision from
an existing Asset while preserving its engineering metadata, symbol and pins.
Do not mutate the old package and do not silently move existing products to the
new revision.

Bind an Asset at the right semantic level:

- Bind an exact switch, motor, connector or complete module to the matching
  diagram instance when the node represents that physical item.
- Bind an IC to its BOM entry when the diagram node represents a custom PCB
  containing that IC. Never show a chip photograph as if it were the whole
  controller or driver board.
- After updating the product Asset lock, regenerate through the declared Sindri
  recipe so the Viewer package copies, hashes and serves the central Asset.

Finish by reporting the acquired exact reference, provenance, verification
state, pin evidence, product locks changed, generation result and remaining
`MISSING_ASSET` items. Never purchase, energize or operate hardware.
