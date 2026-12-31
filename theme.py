"""theme.py — design tokens ported from the Claude Design system (styles.css).

Brand palette re-tuned to the QA Studio logo: an azure→royal-purple gradient.
The single primary is an indigo that bridges both ends of that gradient, so the
UI reads as one family with the mark. Variable names are kept (VIOLET*, etc.)
so call sites elsewhere don't change — only the values moved to indigo-blue.
"""

# ── Colors ────────────────────────────────────────────────────────────────────
BG        = "#FAFBFE"
CARD      = "#FFFFFF"
CARD_2    = "#F4F6FB"
BORDER    = "#E6E8F1"
BORDER_2  = "#EDEFF6"
INK       = "#181A24"
INK_2     = "#6E7180"
INK_3     = "#9FA2B2"

# Sidebar. It follows the mode (values in _PALETTES). RAIL is the solid colour
# behind the app; the sidebar itself is drawn with the see-through RAIL_GLASS.
RAIL      = "#E4EDF8"

# Brand — CYAN primary (neon-cyan design language) + its tints. (Variable names
# kept as VIOLET* so call sites don't change — only the values are cyan now.)
VIOLET      = "#0E9CC0"   # primary (buttons, nav active, accents) — readable cyan
VIOLET_H    = "#0B7E9B"   # hover / pressed (darker cyan)
VIOLET_SOFT = "#D6F4FB"   # soft fill behind icons / badges (light cyan)
VIOLET_INK  = "#0B6E86"   # text on soft fills (deep cyan)
STORY       = "#22D3EE"   # story / log accent (bright neon cyan)

# Brand gradient endpoints — use for brand fills (tile fallbacks, hero accents)
BRAND_GRAD_1 = "#22D3EE"  # bright cyan
BRAND_GRAD_2 = "#0E7490"  # deep cyan

# ── Gradient stops (built into ft.LinearGradient by main.grad) ────────────────
GRAD_BRAND   = ["#22D3EE", "#0E7490"]   # bright → deep cyan (hero/brand bands)
GRAD_PRIMARY = ["#19BDDC", "#0E9CC0"]   # primary buttons / main CTAs (cyan)
GRAD_GREEN   = ["#27A866", "#178A4B"]   # export / confirm buttons — tints of GREEN (#1F9D57) so gradient + solid green buttons read as one tone
GRAD_LOGO    = ["#22D3EE", "#0891B2"]   # logo tile + small brand chips (cyan)
GRAD_NAV_ACT = ["#0B89A8", "#0E9CC0"]   # active nav item highlight (cyan)

GREEN       = "#1F9D57"; GREEN_SOFT = "#E5F6EC"
RED         = "#E0474D"; RED_SOFT   = "#FCEBEC"
AMBER       = "#C2860C"; AMBER_SOFT = "#FAF1DD"

# ── Theme switching (light = default, dark = secondary) ───────────────────────
# Surfaces/inks live in a swappable palette so the whole app can flip at runtime.
# Brand colors (VIOLET*, GREEN/RED/AMBER, brand gradients) are shared.
MODE = "light"

# Glass: the app sits on one soft picture (glass.backdrop) and its surfaces are
# see-through ("#AARRGGBB"). Only the top bar and dialogs blur what is behind
# them; a blur per card would make scrolling heavy. Anything that opens OVER
# other content without a blur of its own needs MENU, which is solid.
# with_opacity() REPLACES the alpha of a see-through token instead of
# multiplying it, so don't use it on them: use HOVER or CARD_2.
_PALETTES = {
    "light": dict(
        BG="#EFF4FB", CARD="#8CFFFFFF", CARD_2="#73FFFFFF", BORDER="#CCFFFFFF",
        BORDER_2="#99FFFFFF", MENU="#F7FAFE", HOVER="#66FFFFFF",
        TRACK="#4D8FA3BF",
        INK="#181A24", INK_2="#4A5166", INK_3="#5C647A",
        VIOLET_SOFT="#4022B8D8", VIOLET_INK="#0B5F75",
        GREEN_SOFT="#3327A866", RED_SOFT="#26E0474D", AMBER_SOFT="#33C2860C",
        RAIL="#E4EDF8", RAIL_2="#66FFFFFF", RAIL_LINE="#B3FFFFFF",
        RAIL_INK="#1B2436", RAIL_DIM="#4C5B73", RAIL_DONE="#33415A",
        RAIL_MUTE="#5C6A82", RAIL_BTN="#59FFFFFF",
        RAIL_GLASS=["#80FFFFFF", "#59FFFFFF"], GRAD_RAIL=["#E9F2FB", "#DDE6F6"],
        GRAD_BAR=["#73FFFFFF", "#4DFFFFFF"], GRAD_DIALOG=["#B3FFFFFF", "#8CEFF6FF"],
        DIALOG_LINE="#F2FFFFFF", SCRIM="#331B2A4A"),
    "dark": dict(
        BG="#0B1024", CARD="#14FFFFFF", CARD_2="#1CFFFFFF", BORDER="#30FFFFFF",
        BORDER_2="#20FFFFFF", MENU="#17213F", HOVER="#1FFFFFFF",
        TRACK="#26FFFFFF",
        INK="#EAF6FB", INK_2="#C3D4E2", INK_3="#9DB2C6",
        VIOLET_SOFT="#3322D3EE", VIOLET_INK="#67E8F9",
        GREEN_SOFT="#3327A866", RED_SOFT="#33E0474D", AMBER_SOFT="#33C2860C",
        RAIL="#0A1128", RAIL_2="#1FFFFFFF", RAIL_LINE="#26FFFFFF",
        RAIL_INK="#E8F3F8", RAIL_DIM="#A7BACB", RAIL_DONE="#D3DEE8",
        RAIL_MUTE="#7F93A8", RAIL_BTN="#0DFFFFFF",
        RAIL_GLASS=["#590B1433", "#73070C20"], GRAD_RAIL=["#0E1A38", "#080C1E"],
        GRAD_BAR=["#40121C3C", "#26121C3C"], GRAD_DIALOG=["#A62A4274", "#B30F1B3E"],
        DIALOG_LINE="#45FFFFFF", SCRIM="#66050810"),
}


def apply_theme(mode):
    """Swap the active surface/ink palette (light|dark). Brand tokens are kept.
    Re-render after calling so controls pick up the new values."""
    global MODE
    MODE = mode if mode in _PALETTES else "light"
    g = globals()
    for k, v in _PALETTES[MODE].items():
        g[k] = v
    return MODE


apply_theme("light")   # defines the tokens that exist only in _PALETTES

# ── Radii ─────────────────────────────────────────────────────────────────────
R_WIN = 16
R_LG  = 14
R     = 10
R_SM  = 7
# Popups (AlertDialog) get their own, slightly larger radius — set centrally in
# dialogs.show_dialog() for every modal in the app. Exposed here so any dialog
# CONTENT that needs to match the outer panel's corners exactly (e.g. a
# gradient header whose top corners must align with the dialog's own top
# corners) references the same number instead of a hardcoded duplicate.
R_DLG = 20

# ── Fonts (loaded in main via fonts=) ─────────────────────────────────────────
F_UI   = "Manrope"
F_MONO = "JetBrains Mono"
F_AR   = "IBM Plex Sans Arabic"

# ── Navigation steps ──────────────────────────────────────────────────────────
NAV = [
    {"id": "setup",  "label": "Setup",  "ix": "S",  "icon": "TUNE"},
    {"id": "run",    "label": "Run",    "ix": "Ru", "icon": "MONITOR_HEART"},
    {"id": "report", "label": "Report", "ix": "Rp", "icon": "DESCRIPTION_OUTLINED"},
    {"id": "automation", "label": "Automation", "ix": "A", "icon": "CODE"},
    {"id": "performance", "label": "Performance", "ix": "P", "icon": "SPEED"},
]

# Provider smart-casing
PROVIDER_DISPLAY = {
    "openai": "OpenAI", "nvidia": "NVIDIA", "anthropic": "Anthropic",
    "gemini": "Gemini", "azure_openai": "Azure OpenAI", "ollama": "Ollama",
    "groq": "Groq", "cerebras": "Cerebras", "openrouter": "OpenRouter",
    "mistral": "Mistral", "deepseek": "DeepSeek", "qwen": "Qwen", "manus": "Manus",
    "minimax": "MiniMax", "glm": "GLM",
}
def disp_name(name):
    if not name:
        return "AI provider"
    return PROVIDER_DISPLAY.get(name, name.replace("_", " ").title())
