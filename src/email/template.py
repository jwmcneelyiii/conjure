"""
Shared branded email wrapper — any module can use this to send
emails that match the tenant's site branding.
"""

from src.db import get_conjure_pool


async def get_branding() -> dict:
    """Fetch the tenant's branding row, or return empty dict."""
    pool = await get_conjure_pool()
    row = await pool.fetchrow("SELECT * FROM branding ORDER BY created_at LIMIT 1")
    return dict(row) if row else {}


def branded_wrap(body_html: str, brand: dict, subject_line: str = "") -> str:
    """Wrap inner HTML content in a branded email shell (header + footer).

    Parameters:
        body_html: The email-specific content (order table, comment text, etc.)
        brand: Dict from the branding table (or empty dict for defaults)
        subject_line: Optional — shown as a heading below the logo
    """
    app_name = brand.get("app_name") or "Our Store"
    logo_url = brand.get("logo_url") or ""
    primary = brand.get("color_primary") or "#2563eb"
    bg = brand.get("color_background") or "#ffffff"
    surface = brand.get("color_surface") or "#f9fafb"
    text_color = brand.get("color_text") or "#111827"
    text_secondary = brand.get("color_text_secondary") or "#6b7280"
    font_body = brand.get("font_body") or "sans-serif"
    font_heading = brand.get("font_heading") or font_body
    border_radius = brand.get("border_radius") or "medium"

    radius_map = {"none": "0", "small": "4px", "medium": "8px", "large": "12px", "pill": "20px"}
    radius = radius_map.get(border_radius, "8px")

    # Logo or text header
    if logo_url:
        logo_html = f'<img src="{logo_url}" alt="{app_name}" style="max-height:48px;max-width:200px;display:inline-block" />'
    else:
        logo_html = f'<div style="font-family:{font_heading};font-size:20px;font-weight:700;color:{bg}">{app_name}</div>'

    # Optional subject heading
    subject_html = ""
    if subject_line:
        subject_html = f'<h1 style="font-family:{font_heading};color:{text_color};font-size:22px;margin:0 0 16px 0">{subject_line}</h1>'

    return f"""
    <div style="background:{bg};padding:0;margin:0;font-family:{font_body}">
      <div style="max-width:600px;margin:0 auto">

        <div style="background:{primary};padding:20px 24px;border-radius:{radius} {radius} 0 0;text-align:center">
          {logo_html}
        </div>

        <div style="padding:28px 24px;background:{bg};color:{text_color};font-size:14px;line-height:1.6">
          {subject_html}
          {body_html}
        </div>

        <div style="background:{surface};padding:16px 24px;border-radius:0 0 {radius} {radius};text-align:center">
          <p style="color:{text_secondary};font-size:12px;margin:0;line-height:1.5">
            If you have any questions, just reply to this email.<br>
            &copy; {app_name}
          </p>
        </div>

      </div>
    </div>
    """
