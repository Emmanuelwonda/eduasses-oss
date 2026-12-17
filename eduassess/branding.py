"""School branding and report-card layout options (framework-free core).

Branding is presentational only: a school name, motto, address, a
primary colour and an optional logo URL, plus layout switches that
show/hide report-card sections. Nothing here invents school data --
empty fields render as absent, and renderers fall back to their
existing ``school_name`` argument when no branding name is set.

Validation is strict because branding values are interpolated into
HTML/CSS and PDF content streams:

* ``primary_colour`` must be a ``#RRGGBB`` hex colour (normalised to
  lowercase), so it can never break out of a CSS declaration.
* ``logo_url`` must be empty, an ``http://``/``https://`` URL, or a
  relative path. ``javascript:``, ``data:``, ``vbscript:`` and every
  other scheme, protocol-relative ``//host`` URLs, whitespace/control
  characters, quotes and angle brackets are rejected, so the value is
  safe inside an ``<img src="...">`` attribute (renderers still escape
  it). The PDF renderer never fetches the logo; see
  :mod:`eduassess.pdf_report`.
* Text fields are stripped and length-capped.

Contrast helpers implement the WCAG 2.x relative-luminance formula.
"""
from __future__ import annotations

import html
import re
from collections.abc import Mapping
from dataclasses import dataclass

_HEX_COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")

# Characters allowed anywhere in a logo URL. Deliberately excludes
# whitespace, control characters, quotes, angle brackets, backtick,
# backslash and braces -- anything that could break out of an HTML
# attribute or smuggle a scheme past the checks below.
_LOGO_URL_CHARS = re.compile(r"^[A-Za-z0-9\-._~:/?#\[\]@!$&()*+,;=%]+$")
_LOGO_RELATIVE_FIRST = re.compile(r"^[A-Za-z0-9/._-]")
_HOSTNAME = re.compile(
    r"^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?"
    r"(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)*$"
)

_NAME_MAX = 120
_MOTTO_MAX = 200
_ADDRESS_MAX = 300
_FOOTER_MAX = 300
_LOGO_URL_MAX = 2048

LAYOUTS = ("classic", "compact")


def _clean_text(value: object, label: str, max_length: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    cleaned = value.strip()
    if len(cleaned) > max_length:
        raise ValueError(f"{label} must be at most {max_length} characters")
    return cleaned


def _validate_colour(value: object, label: str = "primary_colour") -> str:
    """Return the normalised (lowercase) ``#rrggbb`` colour or raise."""
    if not isinstance(value, str) or not _HEX_COLOUR.match(value.strip()):
        raise ValueError(f"{label} must be a #RRGGBB hex colour")
    return value.strip().lower()


def _validate_logo_url(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("logo_url must be a string")
    url = value.strip()
    if not url:
        return ""
    if len(url) > _LOGO_URL_MAX:
        raise ValueError(f"logo_url must be at most {_LOGO_URL_MAX} characters")
    if not _LOGO_URL_CHARS.match(url):
        raise ValueError(
            "logo_url must not contain whitespace, control characters, "
            "quotes or angle brackets"
        )
    lowered = url.lower()
    if lowered.startswith(("http://", "https://")):
        rest = url.split("://", 1)[1]
        authority = re.split(r"[/?#]", rest, maxsplit=1)[0]
        if not authority or "@" in authority:
            raise ValueError("logo_url must have a host and no credentials")
        host, _, port = authority.partition(":")
        if port and not port.isdigit():
            raise ValueError("logo_url port must be numeric")
        if not _HOSTNAME.match(host):
            raise ValueError("logo_url host is not a valid hostname")
        # Normalise only the scheme; the rest is case-sensitive.
        scheme = lowered.split("://", 1)[0]
        return f"{scheme}://{rest}"
    if url.startswith("//"):
        raise ValueError("logo_url must not be protocol-relative")
    if ":" in url:
        # Any other scheme (javascript:, data:, vbscript:, ftp:, ...)
        # or a colon in a relative path is rejected outright.
        raise ValueError(
            "logo_url must be an http:// or https:// URL or a relative path"
        )
    if not _LOGO_RELATIVE_FIRST.match(url):
        raise ValueError(
            "logo_url relative paths must start with '/', a letter, a "
            "digit, '.', '_' or '-'"
        )
    return url


@dataclass(frozen=True)
class SchoolBranding:
    """Presentational school identity for report cards/transcripts."""

    name: str = ""
    motto: str = ""
    address: str = ""
    primary_colour: str = "#1a5276"
    logo_url: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _clean_text(self.name, "name", _NAME_MAX))
        object.__setattr__(
            self, "motto", _clean_text(self.motto, "motto", _MOTTO_MAX)
        )
        object.__setattr__(
            self, "address", _clean_text(self.address, "address", _ADDRESS_MAX)
        )
        object.__setattr__(
            self, "primary_colour", _validate_colour(self.primary_colour)
        )
        object.__setattr__(self, "logo_url", _validate_logo_url(self.logo_url))

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "motto": self.motto,
            "address": self.address,
            "primary_colour": self.primary_colour,
            "logo_url": self.logo_url,
        }


@dataclass(frozen=True)
class ReportLayout:
    """Which report-card sections print, and how tightly.

    ``layout`` is ``"classic"`` (the historical spacing) or
    ``"compact"`` (tighter CSS in HTML, smaller leading/font in PDF).
    The ``show_*`` flags gate the matching sections; ``footer_text``
    prints, escaped, at the bottom of the card.
    """

    layout: str = "classic"
    show_domains: bool = True
    show_attendance: bool = True
    show_remarks: bool = True
    show_promotion: bool = True
    show_position: bool = True
    footer_text: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.layout, str):
            raise ValueError(f"layout must be one of {LAYOUTS}")
        layout = self.layout.strip().lower()
        if layout not in LAYOUTS:
            raise ValueError(f"layout must be one of {LAYOUTS}")
        object.__setattr__(self, "layout", layout)
        for label in ("show_domains", "show_attendance", "show_remarks",
                      "show_promotion", "show_position"):
            if not isinstance(getattr(self, label), bool):
                raise ValueError(f"{label} must be a boolean")
        object.__setattr__(
            self, "footer_text",
            _clean_text(self.footer_text, "footer_text", _FOOTER_MAX),
        )

    @property
    def is_compact(self) -> bool:
        return self.layout == "compact"

    def to_dict(self) -> dict:
        return {
            "layout": self.layout,
            "show_domains": self.show_domains,
            "show_attendance": self.show_attendance,
            "show_remarks": self.show_remarks,
            "show_promotion": self.show_promotion,
            "show_position": self.show_position,
            "footer_text": self.footer_text,
        }


DEFAULT_BRANDING = SchoolBranding()
DEFAULT_LAYOUT = ReportLayout()

_BRANDING_KEYS = ("name", "motto", "address", "primary_colour", "logo_url")
_LAYOUT_KEYS = ("layout", "show_domains", "show_attendance", "show_remarks",
                "show_promotion", "show_position", "footer_text")


def branding_from_dict(data: Mapping | None) -> SchoolBranding:
    """Build branding from a stored dict; unknown keys are ignored.

    ``None`` (or an empty dict) gives :data:`DEFAULT_BRANDING`. Known
    keys are validated exactly as direct construction validates them.
    A :class:`SchoolBranding` passes through unchanged.
    """
    if data is None:
        return DEFAULT_BRANDING
    if isinstance(data, SchoolBranding):
        return data
    if not isinstance(data, Mapping):
        raise ValueError("branding must be a dict or None")
    return SchoolBranding(
        **{key: data[key] for key in _BRANDING_KEYS if key in data}
    )


def layout_from_dict(data: Mapping | None) -> ReportLayout:
    """Build a layout from a stored dict; unknown keys are ignored.

    ``None`` (or an empty dict) gives :data:`DEFAULT_LAYOUT`. A
    :class:`ReportLayout` passes through unchanged.
    """
    if data is None:
        return DEFAULT_LAYOUT
    if isinstance(data, ReportLayout):
        return data
    if not isinstance(data, Mapping):
        raise ValueError("layout must be a dict or None")
    return ReportLayout(
        **{key: data[key] for key in _LAYOUT_KEYS if key in data}
    )


def coerce_branding(branding) -> SchoolBranding | None:
    """Renderer helper: ``None`` stays ``None`` (unbranded default
    output), a dict is validated via :func:`branding_from_dict`, and a
    :class:`SchoolBranding` passes through. Anything else raises."""
    if branding is None or isinstance(branding, SchoolBranding):
        return branding
    if isinstance(branding, Mapping):
        return branding_from_dict(branding)
    raise TypeError("branding must be a SchoolBranding, a dict or None")


def coerce_layout(layout) -> ReportLayout | None:
    """Renderer helper, the layout twin of :func:`coerce_branding`."""
    if layout is None or isinstance(layout, ReportLayout):
        return layout
    if isinstance(layout, Mapping):
        return layout_from_dict(layout)
    raise TypeError("layout must be a ReportLayout, a dict or None")


def _relative_luminance(colour: str) -> float:
    """WCAG 2.x relative luminance of a ``#RRGGBB`` colour."""
    normalised = _validate_colour(colour, label="colour")
    channels = [int(normalised[i:i + 2], 16) / 255.0 for i in (1, 3, 5)]

    def linearise(channel: float) -> float:
        if channel <= 0.03928:
            return channel / 12.92
        return ((channel + 0.055) / 1.055) ** 2.4

    red, green, blue = (linearise(c) for c in channels)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast_ratio(colour_a: str, colour_b: str) -> float:
    """WCAG contrast ratio between two ``#RRGGBB`` colours (1..21)."""
    lum_a = _relative_luminance(colour_a)
    lum_b = _relative_luminance(colour_b)
    lighter, darker = max(lum_a, lum_b), min(lum_a, lum_b)
    return (lighter + 0.05) / (darker + 0.05)


def best_text_colour(background: str) -> str:
    """``"#ffffff"`` or ``"#000000"``, whichever contrasts more on
    ``background`` (white wins an exact tie)."""
    if contrast_ratio(background, "#ffffff") >= contrast_ratio(
        background, "#000000"
    ):
        return "#ffffff"
    return "#000000"


def contrast_warning(colour: str) -> str | None:
    """Warn when white text on ``colour`` misses WCAG AA (4.5:1).

    One of white/black always reaches about 4.58:1 against any colour
    (their ratios multiply to 21), so "neither is readable" cannot
    happen; the useful warning is that *white* text -- the usual
    choice on a coloured header -- is unsuitable, in which case black
    text necessarily passes AA and is suggested instead. Returns
    ``None`` when white text already reaches 4.5:1.
    """
    normalised = _validate_colour(colour, label="colour")
    ratio = contrast_ratio(normalised, "#ffffff")
    if ratio >= 4.5:
        return None
    return (
        f"White text on {normalised} has a contrast ratio of "
        f"{ratio:.2f}:1, below the WCAG AA minimum of 4.5:1; "
        "use dark text on this colour instead."
    )


def school_header_html(branding: SchoolBranding | None,
                       fallback_name: str = "School") -> str:
    """Escaped HTML school header shared by the HTML renderers.

    Without branding this is exactly the historical ``<h1>``. With
    branding, the school name (or ``fallback_name`` when the branding
    name is empty) is coloured with the primary colour, and the logo,
    motto and address appear when set. Every value is HTML-escaped;
    the colour and logo URL were already validated on construction.
    """
    if branding is None:
        return f"<h1>{html.escape(fallback_name)}</h1>"
    name = branding.name or fallback_name
    parts = [
        f'<header class="school-header" '
        f'style="border-bottom:3px solid {branding.primary_colour}">'
    ]
    if branding.logo_url:
        parts.append(
            f'<img class="school-logo" src="{html.escape(branding.logo_url)}" '
            f'alt="{html.escape(name)} logo">'
        )
    parts.append(
        f'<h1 style="color:{branding.primary_colour}">'
        f"{html.escape(name)}</h1>"
    )
    if branding.motto:
        parts.append(
            f'<p class="school-motto"><em>{html.escape(branding.motto)}</em></p>'
        )
    if branding.address:
        parts.append(
            f'<p class="school-address">{html.escape(branding.address)}</p>'
        )
    parts.append("</header>")
    return "\n".join(parts)


def branding_style_html(branding: SchoolBranding | None) -> str:
    """Extra CSS colouring table headers with the primary colour.

    Empty without branding, so default output is unchanged. Header
    text uses whichever of white/black contrasts better.
    """
    if branding is None:
        return ""
    text_colour = best_text_colour(branding.primary_colour)
    return (
        f"\nth{{background:{branding.primary_colour};color:{text_colour}}}"
        f"\nh2{{color:{branding.primary_colour}}}"
    )
