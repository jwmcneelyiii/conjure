"""Volcano Knowledge MCP server.

Demo MCP server for Conjure development. Exposes tools, resources, and
prompts about volcanoes so we can exercise the full client surface.

Run:  poetry run python mcp-servers/volcano/server.py
Then point Conjure's MCP data connection at http://127.0.0.1:8901/mcp
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP


DATA_PATH = Path(__file__).parent / "data.json"
DATA: dict[str, Any] = json.loads(DATA_PATH.read_text())

mcp = FastMCP("volcano-knowledge", host="127.0.0.1", port=8901)


def _slugify(name: str) -> str:
    return (
        name.lower()
        .replace("ó", "o").replace("é", "e").replace("ö", "o").replace("ü", "u")
        .replace("ñ", "n").replace("ä", "a")
        .replace(" ", "_").replace(".", "").replace(",", "")
        .replace("'", "").replace("-", "_")
    )


def _find_volcano(name_or_slug: str) -> tuple[str, dict] | None:
    slug = _slugify(name_or_slug)
    if slug in DATA["volcanoes"]:
        return slug, DATA["volcanoes"][slug]
    for k, v in DATA["volcanoes"].items():
        if _slugify(v["name"]) == slug:
            return k, v
    return None


def _find_term(term: str) -> dict | None:
    slug = _slugify(term)
    return DATA["terms"].get(slug)


# ----- Tools (model-callable) ---------------------------------------------

@mcp.tool()
def lookup_term(term: str) -> str:
    """Look up a volcanology term and return its definition.

    Args:
        term: A volcanology term, e.g. "VEI", "pyroclastic flow", "caldera".
    """
    entry = _find_term(term)
    if not entry:
        available = ", ".join(sorted(t["term"] for t in DATA["terms"].values()))
        return f"No definition found for '{term}'. Known terms: {available}."
    out = f"{entry['term']}"
    if "full_name" in entry:
        out += f" ({entry['full_name']})"
    return f"{out}\n\n{entry['definition']}"


@mcp.tool()
def list_terms() -> list[str]:
    """List every term in the volcanology dictionary."""
    return sorted(t["term"] for t in DATA["terms"].values())


@mcp.tool()
def get_volcano(name: str) -> dict:
    """Return structured facts about a specific volcano.

    Args:
        name: The volcano's name, e.g. "Mount St. Helens", "Kilauea", "Etna".
    """
    found = _find_volcano(name)
    if not found:
        return {
            "error": f"No volcano named '{name}' in the dataset.",
            "available": sorted(v["name"] for v in DATA["volcanoes"].values()),
        }
    _, v = found
    return v


@mcp.tool()
def list_volcanoes() -> list[str]:
    """List every volcano in the dataset."""
    return sorted(v["name"] for v in DATA["volcanoes"].values())


@mcp.tool()
def search_volcanoes(
    region: str | None = None,
    volcano_type: str | None = None,
    min_vei: int | None = None,
    country: str | None = None,
) -> list[dict]:
    """Search volcanoes by region, type, country, or minimum last-eruption VEI.

    Args:
        region: e.g. "ring_of_fire", "east_african_rift", "mediterranean".
        volcano_type: e.g. "stratovolcano", "shield_volcano", "caldera".
        min_vei: Minimum VEI of last major eruption (0-8).
        country: Country name, e.g. "Japan", "Indonesia", "USA".
    """
    results = []
    for v in DATA["volcanoes"].values():
        if region and v["region"] != _slugify(region):
            continue
        if volcano_type and v["type"] != _slugify(volcano_type):
            continue
        if country and v["country"].lower() != country.lower():
            continue
        if min_vei is not None and (v.get("last_major_vei") or 0) < min_vei:
            continue
        results.append({
            "name": v["name"],
            "country": v["country"],
            "type": v["type"],
            "region": v["region"],
            "last_major_vei": v.get("last_major_vei"),
        })
    return results


@mcp.tool()
def get_eruption_readiness(volcano_name: str) -> dict:
    """Return the current alert level for a volcano. DEMO DATA — not real-time.

    Args:
        volcano_name: The volcano's name.
    """
    found = _find_volcano(volcano_name)
    if not found:
        return {"error": f"No volcano named '{volcano_name}' in the dataset."}
    slug, v = found
    status = DATA["readiness"].get(slug)
    if not status:
        return {"error": f"No readiness data for {v['name']}."}
    return {
        "volcano": v["name"],
        **status,
        "disclaimer": DATA["readiness"]["_disclaimer"],
    }


# ----- Resources (application-selectable context) -------------------------

@mcp.resource("volcano://region/{region_id}", mime_type="text/markdown")
def region_essay(region_id: str) -> str:
    """An essay on the geology and history of a volcanic region."""
    region = DATA["regions"].get(_slugify(region_id))
    if not region:
        available = ", ".join(DATA["regions"].keys())
        return f"No region '{region_id}'. Available: {available}."
    return f"# {region['name']}\n\n{region['essay']}"


@mcp.resource("volcano://reference/vei-scale", mime_type="text/markdown")
def vei_scale_reference() -> str:
    """The Volcanic Explosivity Index scale, with examples at each step."""
    return (
        "# Volcanic Explosivity Index (VEI)\n\n"
        "A logarithmic scale (0-8) of eruption explosivity.\n\n"
        "| VEI | Description    | Ejecta vol. | Plume height | Example                         |\n"
        "|-----|----------------|-------------|--------------|---------------------------------|\n"
        "| 0   | Non-explosive  | <0.0001 km³ | <0.1 km      | Kilauea (typical)                |\n"
        "| 1   | Gentle         | <0.001 km³  | 0.1-1 km     | Stromboli                       |\n"
        "| 2   | Explosive      | <0.01 km³   | 1-5 km       | Galeras 1992                    |\n"
        "| 3   | Severe         | <0.1 km³    | 3-15 km      | Nevado del Ruiz 1985            |\n"
        "| 4   | Cataclysmic    | <1 km³      | 10-25 km     | Eyjafjallajökull 2010           |\n"
        "| 5   | Paroxysmal     | <10 km³     | >25 km       | Mount St. Helens 1980, Vesuvius 79 AD |\n"
        "| 6   | Colossal       | <100 km³    | >25 km       | Krakatoa 1883, Pinatubo 1991    |\n"
        "| 7   | Mega-colossal  | <1000 km³   | >25 km       | Tambora 1815                    |\n"
        "| 8   | Supercolossal  | >1000 km³   | >25 km       | Toba 74,000 BP, Yellowstone past|\n"
    )


@mcp.resource("volcano://reference/alert-levels", mime_type="text/markdown")
def alert_levels_reference() -> str:
    """The four-level volcano alert system used by the USGS and many other agencies."""
    return (
        "# Volcano Alert Levels (USGS / common four-level system)\n\n"
        "- **Normal (Green)** — Typical background, non-eruptive activity.\n"
        "- **Advisory (Yellow)** — Elevated unrest above known background.\n"
        "- **Watch (Orange)** — Heightened or escalating unrest with increased eruption potential, or eruption underway with limited hazards.\n"
        "- **Warning (Red)** — Highly hazardous eruption imminent, underway, or suspected.\n\n"
        "Aviation color codes use the same four colors and run in parallel for ash-cloud hazards to flights."
    )


# ----- Prompts (user-invoked templates) -----------------------------------

@mcp.prompt()
def explain_volcano(name: str) -> str:
    """A prompt to explain a volcano for a general audience."""
    return (
        f"Explain the volcano '{name}' for a curious general audience. "
        "Cover: (1) where it is and its tectonic setting, (2) what type of "
        "volcano it is and what that means for its eruption style, (3) its "
        "most significant historical eruption, and (4) its current status "
        "and hazards. Keep it under 300 words and avoid heavy jargon — "
        "define any technical terms in plain language."
    )


@mcp.prompt()
def compare_volcanoes(volcano_a: str, volcano_b: str) -> str:
    """A prompt to compare two volcanoes side-by-side."""
    return (
        f"Compare {volcano_a} and {volcano_b} along these dimensions: "
        "tectonic setting, volcano type, eruption style, largest historical "
        "eruption (with VEI), and current hazard profile. Present as a "
        "side-by-side comparison, then end with one paragraph on what the "
        "comparison tells us about volcanic diversity."
    )


@mcp.prompt()
def risk_briefing(region: str) -> str:
    """A prompt to generate a one-page volcanic risk briefing for a region."""
    return (
        f"Write a one-page volcanic risk briefing for the {region} region. "
        "Include: tectonic context, the most significant active volcanoes, "
        "the populations most at risk, and the dominant hazard types (e.g. "
        "pyroclastic flows, lahars, ash fall, lava). Target audience: a "
        "regional emergency management coordinator who is not a volcanologist."
    )


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
