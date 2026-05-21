#!/usr/bin/env python3
"""
Emit every Tailwind v3 utility class we want present in the kitchen-sink
build. Tailwind scans content files for literal class-name matches and
emits only the classes it sees — this gives us deterministic enumeration
without the regex-safelist OOM.
"""

OUT = []

def add(*classes):
    OUT.extend(classes)

# Variants we want available on most utilities. Keep this list lean —
# every utility × variant multiplies the output.
VARIANTS = ["", "sm:", "md:", "lg:", "xl:", "2xl:",
            "hover:", "focus:", "active:", "disabled:",
            "dark:", "group-hover:", "focus-within:", "focus-visible:"]

def with_variants(class_name):
    for v in VARIANTS:
        OUT.append(v + class_name)

# ── Colors ────────────────────────────────────────────────────────────
COLORS = ["slate", "gray", "zinc", "neutral", "stone",
          "red", "orange", "amber", "yellow", "lime", "green", "emerald",
          "teal", "cyan", "sky", "blue", "indigo", "violet", "purple",
          "fuchsia", "pink", "rose"]
SHADES = ["50", "100", "200", "300", "400", "500", "600", "700",
          "800", "900", "950"]
SPECIAL_COLORS = ["black", "white", "transparent", "current", "inherit"]
COLOR_PREFIXES = ["bg", "text", "border", "ring", "ring-offset", "from", "via", "to",
                  "divide", "placeholder", "accent", "caret", "outline",
                  "fill", "stroke", "decoration", "shadow"]

for prefix in COLOR_PREFIXES:
    for color in COLORS:
        for shade in SHADES:
            with_variants(f"{prefix}-{color}-{shade}")
    for color in SPECIAL_COLORS:
        with_variants(f"{prefix}-{color}")

# Gradients
for stop in ["from", "via", "to"]:
    for color in COLORS:
        for shade in SHADES:
            with_variants(f"{stop}-{color}-{shade}")

# ── Spacing scale ─────────────────────────────────────────────────────
SPACING = ["0", "0.5", "1", "1.5", "2", "2.5", "3", "3.5", "4", "5", "6",
           "7", "8", "9", "10", "11", "12", "14", "16", "20", "24", "28",
           "32", "36", "40", "44", "48", "52", "56", "60", "64", "72",
           "80", "96", "px"]
SPACING_NEG = ["-" + s for s in SPACING if s != "px"]
SPACING_FRAC = ["1/2", "1/3", "2/3", "1/4", "2/4", "3/4", "1/5", "2/5", "3/5",
                "4/5", "1/6", "2/6", "3/6", "4/6", "5/6",
                "1/12", "2/12", "3/12", "4/12", "5/12", "6/12", "7/12",
                "8/12", "9/12", "10/12", "11/12",
                "full", "auto", "screen", "min", "max", "fit"]

SPACING_PREFIXES = ["p", "pt", "pr", "pb", "pl", "px", "py", "ps", "pe",
                    "m", "mt", "mr", "mb", "ml", "mx", "my", "ms", "me",
                    "gap", "gap-x", "gap-y",
                    "space-x", "space-y",
                    "scroll-m", "scroll-mt", "scroll-mr", "scroll-mb",
                    "scroll-ml", "scroll-mx", "scroll-my",
                    "scroll-p", "scroll-pt", "scroll-pr", "scroll-pb",
                    "scroll-pl", "scroll-px", "scroll-py"]

for prefix in SPACING_PREFIXES:
    for s in SPACING:
        with_variants(f"{prefix}-{s}")
    if prefix.startswith("m") or prefix.startswith("scroll-m"):
        for s in SPACING_NEG:
            with_variants(f"{prefix}{s}")
    # auto for margin
    if prefix.startswith("m"):
        with_variants(f"{prefix}-auto")

# ── Sizing (w, h, min-w, min-h, max-w, max-h, size) ──────────────────
SIZE_PREFIXES = ["w", "h", "min-w", "min-h", "max-w", "max-h", "size"]
SIZE_VALUES = SPACING + SPACING_FRAC + ["px"]
MAX_W_SPECIAL = ["xs", "sm", "md", "lg", "xl", "2xl", "3xl", "4xl", "5xl",
                 "6xl", "7xl", "prose", "screen-sm", "screen-md", "screen-lg",
                 "screen-xl", "screen-2xl", "none"]

for prefix in SIZE_PREFIXES:
    for v in SIZE_VALUES:
        with_variants(f"{prefix}-{v}")

for v in MAX_W_SPECIAL:
    with_variants(f"max-w-{v}")
    with_variants(f"min-w-{v}")

# ── Typography ────────────────────────────────────────────────────────
TEXT_SIZES = ["xs", "sm", "base", "lg", "xl", "2xl", "3xl", "4xl", "5xl",
              "6xl", "7xl", "8xl", "9xl"]
for size in TEXT_SIZES:
    with_variants(f"text-{size}")

FONT_WEIGHTS = ["thin", "extralight", "light", "normal", "medium",
                "semibold", "bold", "extrabold", "black"]
for w in FONT_WEIGHTS:
    with_variants(f"font-{w}")

FONT_FAMILIES = ["sans", "serif", "mono"]
for f in FONT_FAMILIES:
    with_variants(f"font-{f}")

TEXT_ALIGN = ["left", "center", "right", "justify", "start", "end"]
for a in TEXT_ALIGN:
    with_variants(f"text-{a}")

LEADING = ["3", "4", "5", "6", "7", "8", "9", "10", "none", "tight",
           "snug", "normal", "relaxed", "loose"]
for l in LEADING:
    with_variants(f"leading-{l}")

TRACKING = ["tighter", "tight", "normal", "wide", "wider", "widest"]
for t in TRACKING:
    with_variants(f"tracking-{t}")

LIST_STYLE = ["none", "disc", "decimal", "inside", "outside"]
for l in LIST_STYLE:
    with_variants(f"list-{l}")

for s in ["italic", "not-italic", "underline", "line-through", "no-underline",
          "overline", "uppercase", "lowercase", "capitalize", "normal-case",
          "truncate", "antialiased", "subpixel-antialiased"]:
    with_variants(s)

# Whitespace, word break, hyphens
for w in ["whitespace-normal", "whitespace-nowrap", "whitespace-pre",
          "whitespace-pre-line", "whitespace-pre-wrap", "whitespace-break-spaces",
          "break-normal", "break-words", "break-all", "break-keep",
          "hyphens-none", "hyphens-manual", "hyphens-auto"]:
    with_variants(w)

# Line clamp
for n in ["1", "2", "3", "4", "5", "6", "none"]:
    with_variants(f"line-clamp-{n}")

# ── Layout / display ──────────────────────────────────────────────────
for d in ["block", "inline-block", "inline", "flex", "inline-flex", "table",
          "inline-table", "table-caption", "table-cell", "table-column",
          "table-column-group", "table-footer-group", "table-header-group",
          "table-row-group", "table-row", "flow-root", "grid", "inline-grid",
          "contents", "list-item", "hidden", "sr-only", "not-sr-only"]:
    with_variants(d)

for p in ["static", "fixed", "absolute", "relative", "sticky"]:
    with_variants(p)

for v in ["visible", "invisible", "collapse"]:
    with_variants(v)

# ── Position offsets ──────────────────────────────────────────────────
POS_PREFIXES = ["top", "right", "bottom", "left", "inset", "inset-x", "inset-y",
                "start", "end"]
POS_VALUES = SPACING + ["auto", "full", "1/2", "1/3", "2/3", "1/4", "2/4", "3/4"]
for prefix in POS_PREFIXES:
    for v in POS_VALUES:
        with_variants(f"{prefix}-{v}")
    for v in SPACING_NEG:
        with_variants(f"{prefix}{v}")

# z-index
for z in ["0", "10", "20", "30", "40", "50", "auto"]:
    with_variants(f"z-{z}")
for z in ["10", "20", "30", "40", "50"]:
    with_variants(f"-z-{z}")

# ── Flex & Grid ───────────────────────────────────────────────────────
for f in ["flex-row", "flex-row-reverse", "flex-col", "flex-col-reverse",
          "flex-wrap", "flex-wrap-reverse", "flex-nowrap",
          "flex-1", "flex-auto", "flex-initial", "flex-none"]:
    with_variants(f)

for b in ["0", "1/2", "1/3", "2/3", "1/4", "2/4", "3/4", "1/5", "2/5", "3/5",
          "4/5", "1/6", "5/6", "full", "auto"]:
    with_variants(f"basis-{b}")
for b in SPACING:
    with_variants(f"basis-{b}")

for g in ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "none", "auto"]:
    with_variants(f"grow-{g}" if g != "1" else "grow")
    with_variants(f"shrink-{g}" if g != "1" else "shrink")
    with_variants(f"order-{g}")
for c in ["order-first", "order-last", "order-none", "grow-0", "shrink-0"]:
    with_variants(c)

# Grid template cols/rows
for n in ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "none", "subgrid"]:
    with_variants(f"grid-cols-{n}")
    with_variants(f"grid-rows-{n}")

# Col-span / row-span
for n in ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "auto", "full"]:
    with_variants(f"col-span-{n}")
    with_variants(f"row-span-{n}")
for n in ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12", "13", "auto"]:
    with_variants(f"col-start-{n}")
    with_variants(f"col-end-{n}")
    with_variants(f"row-start-{n}")
    with_variants(f"row-end-{n}")

# Justify / items / content / self / place
JUSTIFY = ["normal", "start", "end", "center", "between", "around", "evenly", "stretch"]
ITEMS = ["start", "end", "center", "baseline", "stretch"]
ALIGN_CONTENT = ["normal", "center", "start", "end", "between", "around", "evenly", "baseline", "stretch"]

for v in JUSTIFY:
    with_variants(f"justify-{v}")
    with_variants(f"justify-items-{v}" if v in ["start", "end", "center", "stretch"] else f"justify-{v}")
    with_variants(f"justify-self-{v}" if v in ["auto", "start", "end", "center", "stretch"] else f"justify-{v}")
for v in ["auto", "start", "end", "center", "stretch"]:
    with_variants(f"justify-self-{v}")
    with_variants(f"justify-items-{v}")
for v in ITEMS:
    with_variants(f"items-{v}")
for v in ALIGN_CONTENT:
    with_variants(f"content-{v}")
for v in ["auto", "start", "end", "center", "stretch", "baseline"]:
    with_variants(f"self-{v}")
for v in ["content", "items", "self"]:
    for vv in ["start", "end", "center", "stretch", "baseline"]:
        with_variants(f"place-{v}-{vv}")
for c in ["place-content-between", "place-content-around", "place-content-evenly"]:
    with_variants(c)

# ── Borders ───────────────────────────────────────────────────────────
BORDER_WIDTHS = ["0", "2", "4", "8"]
BORDER_SIDES = ["", "-t", "-r", "-b", "-l", "-x", "-y", "-s", "-e"]
for side in BORDER_SIDES:
    with_variants(f"border{side}")
    for w in BORDER_WIDTHS:
        with_variants(f"border{side}-{w}")

# Divide
for axis in ["x", "y"]:
    for w in ["0", "2", "4", "8", "reverse"]:
        with_variants(f"divide-{axis}-{w}" if w != "reverse" else f"divide-{axis}-reverse")
    with_variants(f"divide-{axis}")
for s in ["solid", "dashed", "dotted", "double", "none"]:
    with_variants(f"divide-{s}")
    with_variants(f"border-{s}")

# Border radius
RADII = ["none", "sm", "", "md", "lg", "xl", "2xl", "3xl", "full"]
RADIUS_CORNERS = ["", "-t", "-r", "-b", "-l", "-tl", "-tr", "-br", "-bl",
                  "-s", "-e", "-ss", "-se", "-ee", "-es"]
for corner in RADIUS_CORNERS:
    for r in RADII:
        if r:
            with_variants(f"rounded{corner}-{r}")
        else:
            with_variants(f"rounded{corner}")

# Outline
for w in ["0", "1", "2", "4", "8"]:
    with_variants(f"outline-{w}")
for s in ["none", "solid", "dashed", "dotted", "double"]:
    with_variants(f"outline-{s}")
for c in ["outline", "outline-offset-0", "outline-offset-1", "outline-offset-2",
          "outline-offset-4", "outline-offset-8"]:
    with_variants(c)

# Ring
for w in ["0", "1", "2", "4", "8"]:
    with_variants(f"ring-{w}")
    with_variants(f"ring-offset-{w}")
for c in ["ring", "ring-inset"]:
    with_variants(c)

# ── Effects ───────────────────────────────────────────────────────────
SHADOW_SIZES = ["sm", "", "md", "lg", "xl", "2xl", "inner", "none"]
for s in SHADOW_SIZES:
    if s:
        with_variants(f"shadow-{s}")
    else:
        with_variants("shadow")

OPACITY = ["0", "5", "10", "15", "20", "25", "30", "35", "40", "45", "50",
           "55", "60", "65", "70", "75", "80", "85", "90", "95", "100"]
for o in OPACITY:
    with_variants(f"opacity-{o}")

# Blend modes
for m in ["normal", "multiply", "screen", "overlay", "darken", "lighten",
          "color-dodge", "color-burn", "hard-light", "soft-light", "difference",
          "exclusion", "hue", "saturation", "color", "luminosity"]:
    with_variants(f"mix-blend-{m}")
    with_variants(f"bg-blend-{m}")

# Filters
for v in ["none", "sm", "", "md", "lg", "xl", "2xl", "3xl"]:
    if v:
        with_variants(f"blur-{v}")
        with_variants(f"backdrop-blur-{v}")
    else:
        with_variants("blur")
        with_variants("backdrop-blur")

for n in ["0", "50", "75", "90", "95", "100", "105", "110", "125", "150", "200"]:
    with_variants(f"brightness-{n}")
    with_variants(f"contrast-{n}")
    with_variants(f"saturate-{n}")
    with_variants(f"backdrop-brightness-{n}")
    with_variants(f"backdrop-contrast-{n}")
    with_variants(f"backdrop-saturate-{n}")
for n in ["0", "100"]:
    with_variants(f"grayscale-{n}" if n == "0" else "grayscale")
    with_variants(f"invert-{n}" if n == "0" else "invert")
    with_variants(f"sepia-{n}" if n == "0" else "sepia")

# ── Transitions / animation ───────────────────────────────────────────
for t in ["none", "all", "", "colors", "opacity", "shadow", "transform"]:
    if t:
        with_variants(f"transition-{t}")
    else:
        with_variants("transition")

for d in ["75", "100", "150", "200", "300", "500", "700", "1000"]:
    with_variants(f"duration-{d}")
    with_variants(f"delay-{d}")

for e in ["linear", "in", "out", "in-out"]:
    with_variants(f"ease-{e}")

for a in ["none", "spin", "ping", "pulse", "bounce"]:
    with_variants(f"animate-{a}")

# ── Transforms ────────────────────────────────────────────────────────
for c in ["transform", "transform-none", "transform-gpu", "transform-cpu"]:
    with_variants(c)

SCALE = ["0", "50", "75", "90", "95", "100", "105", "110", "125", "150"]
for s in SCALE:
    with_variants(f"scale-{s}")
    with_variants(f"scale-x-{s}")
    with_variants(f"scale-y-{s}")

ROTATE = ["0", "1", "2", "3", "6", "12", "45", "90", "180"]
for r in ROTATE:
    with_variants(f"rotate-{r}")
    with_variants(f"-rotate-{r}")

for s in SPACING:
    with_variants(f"translate-x-{s}")
    with_variants(f"translate-y-{s}")
for s in SPACING_NEG:
    with_variants(f"translate-x{s}")
    with_variants(f"translate-y{s}")
for f in ["1/2", "1/3", "2/3", "1/4", "2/4", "3/4", "full"]:
    with_variants(f"translate-x-{f}")
    with_variants(f"translate-y-{f}")

for s in ["0", "1", "2", "3", "6", "12"]:
    with_variants(f"skew-x-{s}")
    with_variants(f"skew-y-{s}")

for o in ["center", "top", "top-right", "right", "bottom-right", "bottom",
          "bottom-left", "left", "top-left"]:
    with_variants(f"origin-{o}")

# ── Interactivity ─────────────────────────────────────────────────────
for c in ["auto", "default", "pointer", "wait", "text", "move", "help",
          "not-allowed", "none", "context-menu", "progress", "cell",
          "crosshair", "vertical-text", "alias", "copy", "no-drop",
          "grab", "grabbing", "all-scroll", "col-resize", "row-resize",
          "n-resize", "e-resize", "s-resize", "w-resize", "ne-resize",
          "nw-resize", "se-resize", "sw-resize", "ew-resize", "ns-resize",
          "nesw-resize", "nwse-resize", "zoom-in", "zoom-out"]:
    with_variants(f"cursor-{c}")

for p in ["none", "auto"]:
    with_variants(f"pointer-events-{p}")

for s in ["none", "text", "all", "auto"]:
    with_variants(f"select-{s}")

for r in ["none", "x", "y", ""]:
    if r:
        with_variants(f"resize-{r}")
    else:
        with_variants("resize")

for a in ["none", "auto"]:
    with_variants(f"appearance-{a}")

for s in ["auto", "smooth"]:
    with_variants(f"scroll-{s}")

# ── Overflow ──────────────────────────────────────────────────────────
for v in ["auto", "hidden", "clip", "visible", "scroll"]:
    with_variants(f"overflow-{v}")
    with_variants(f"overflow-x-{v}")
    with_variants(f"overflow-y-{v}")

for v in ["auto", "contain", "none"]:
    with_variants(f"overscroll-{v}")
    with_variants(f"overscroll-x-{v}")
    with_variants(f"overscroll-y-{v}")

# ── Object fit / position ─────────────────────────────────────────────
for f in ["contain", "cover", "fill", "none", "scale-down"]:
    with_variants(f"object-{f}")
for p in ["bottom", "center", "left", "left-bottom", "left-top", "right",
          "right-bottom", "right-top", "top"]:
    with_variants(f"object-{p}")

# Aspect ratio
for a in ["auto", "square", "video"]:
    with_variants(f"aspect-{a}")

# ── Backgrounds (non-color) ───────────────────────────────────────────
for v in ["fixed", "local", "scroll"]:
    with_variants(f"bg-{v}")
for v in ["border", "padding", "content", "text"]:
    with_variants(f"bg-clip-{v}")
for v in ["border", "padding", "content"]:
    with_variants(f"bg-origin-{v}")
for v in ["repeat", "no-repeat", "repeat-x", "repeat-y", "repeat-round",
          "repeat-space"]:
    with_variants(f"bg-{v}")
for v in ["auto", "cover", "contain"]:
    with_variants(f"bg-{v}")
for v in ["bottom", "center", "left", "left-bottom", "left-top", "right",
          "right-bottom", "right-top", "top"]:
    with_variants(f"bg-{v}")
for v in ["none", "to-t", "to-tr", "to-r", "to-br", "to-b", "to-bl",
          "to-l", "to-tl"]:
    with_variants(f"bg-gradient-{v}")

# Tables
for v in ["auto", "fixed"]:
    with_variants(f"table-{v}")
for v in ["collapse", "separate"]:
    with_variants(f"border-{v}")
for v in ["top", "bottom"]:
    with_variants(f"caption-{v}")

# Write classes.txt
with open("classes.txt", "w") as f:
    for cls in sorted(set(OUT)):
        f.write(cls + "\n")

print(f"Wrote {len(set(OUT))} unique classes to classes.txt")
