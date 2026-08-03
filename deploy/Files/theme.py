"""theme.py — colour tokens baked in at build time from tokens.css.
Dark = kiosk default. Light values available via tok(name, light=True)."""

TOKENS_DARK = {
    'action-solid':     '#E8ECF3',
    'border-default':   '#2C3547',
    'st-crit-solid':    '#F97066',
    'st-good-solid':    '#47CD89',
    'st-learn-solid':   '#9E77ED',
    'st-neutral-solid': '#667085',
    'st-warn-solid':    '#FDB022',
    'surface-overlay':  '#1A2130',
    'surface-page':     '#0B0E14',
    'surface-raised':   '#131822',
    'text-inverse':     '#0B0E14',
    'text-primary':     '#E8ECF3',
    'text-secondary':   '#98A2B3',
}

TOKENS_LIGHT = {
    'action-solid':     '#16181D',
    'border-default':   '#D0D5DD',
    'st-crit-solid':    '#F04438',
    'st-good-solid':    '#129E63',
    'st-learn-solid':   '#7F56D9',
    'st-neutral-solid': '#98A2B3',
    'st-warn-solid':    '#F79009',
    'surface-overlay':  '#FFFFFF',
    'surface-page':     '#F7F8FA',
    'surface-raised':   '#FFFFFF',
    'text-inverse':     '#FFFFFF',
    'text-primary':     '#101828',
    'text-secondary':   '#475467',
}

def tok(name, light=False):
    """Return '#RRGGBB' for a token name. Falls back to hot-pink on miss."""
    d = TOKENS_LIGHT if light else TOKENS_DARK
    return d.get(name, '#FF00FF')
