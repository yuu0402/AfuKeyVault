"""Which models a real test uses: each vendor's current flagship, never a free or small one.

One hand-written table (names as vendors list them on 2026-12-24); there is no price list to work it out from.
Within a vendor the order is dearest first, and a model further down is only used when the one above is not listed
or this key was told it may not use it. A vendor missing here, or a list with none of these, is simply not tested.
"""
import re

ANTHROPIC = ("claude-opus-5-6", "claude-sonnet-5-6", "claude-opus-5-5", "claude-sonnet-5-5", "claude-opus-5",
             "claude-sonnet-5")
OPENAI = ("gpt-6-3-astra", "gpt-6-2-astra", "gpt-6-2-sol", "gpt-6-1-sol", "gpt-6-astra", "gpt-6-sol")
# Google tells new keys to use carbon where argon is withdrawn.
GEMINI = ("gemini-4-argon", "gemini-4-carbon", "gemini-4-neon", "gemini-3-1-pro-preview", "gemini-2-5-pro")
DEEPSEEK = ("deepseek-v4-pro",)
XAI = ("grok-4-7", "grok-4-6", "grok-4-5")
QWEN = ("qwen4-max", "qwen3-8-max", "qwen3-7-max")
GLM = ("glm-5-4", "glm-5-3", "glm-5-2")
KIMI = ("kimi-k3-1-pro", "kimi-k2-6")
MINIMAX = ("minimax-m4", "minimax-m3")
DOUBAO = ("doubao-seed-2-1-pro", "doubao-seed-2-0-pro")
# Sites that serve many vendors' models (relays, OpenRouter, Perplexity): the same flagships, in this order.
ANY = ANTHROPIC[:2] + OPENAI[:1] + GEMINI[:1] + XAI[:1] + DEEPSEEK + ANTHROPIC[2:] + OPENAI[1:] + GEMINI[1:] + \
    XAI[1:] + QWEN + GLM + KIMI + MINIMAX + DOUBAO
TIERS = {"Anthropic": ANTHROPIC, "OpenAI": OPENAI, "Gemini": GEMINI, "deepseek": DEEPSEEK, "xAI": XAI,
         "qwen": QWEN, "glm": GLM, "moonshot": KIMI, "minimax": MINIMAX, "ark": DOUBAO,
         # Hosts of other people's open models: their largest.
         "Groq": ("gpt-oss-120b",), "NVIDIA": ("nemotron-3-ultra-550b-a55b", "kimi-k3-1-pro"),
         "InternAI": ("kimi-k3-1-pro", "glm-5-3"), "router": ANY, "silicon": ANY, "Perplexity": ANY}
# OpenRouter's catalogue is too large for the free read to keep; these were in it on 2026-12-24.
OPENROUTER = ("anthropic/claude-opus-5.6", "anthropic/claude-sonnet-5.6", "openai/gpt-6.3-astra",
              "google/gemini-4-argon", "x-ai/grok-4.7", "deepseek/deepseek-v4-pro")


# On a site that serves many vendors, these are what "its flagship works" has to mean when it lists any of them.
HEADLINE = ANTHROPIC[:2] + OPENAI[:1] + GEMINI[:2] + XAI[:1] + DEEPSEEK


def norm(name):
    """One spelling for one model: no site or "models/" prefix, dots as dashes, no release date."""
    n = str(name).lower().split(":")[0].rsplit("/", 1)[-1].replace(".", "-")
    return re.sub(r"-(\d{4}-\d{2}-\d{2}|\d{8}|\d{6}|\d{4})$", "", n)


def same(asked, reported):
    """Whether the reply names the model asked for: a site prefix or a release date may differ, nothing else."""
    def bare(name):
        return re.sub(r"-(\d{4}-\d{2}-\d{2}|\d{8}|\d{6}|\d{4})$", "", str(name).strip().rsplit("/", 1)[-1])
    return bare(asked) == bare(reported)


def free(name):
    return bool(re.search(r"(:|-|/)free($|[:/])", str(name).lower()))


def tier(vendor, name):
    """Its place in the vendor's list (0 is the dearest), or None for anything that does not count."""
    names = ANY if vendor is None else TIERS.get(vendor, ())
    n = norm(name)
    return None if free(name) or n not in names else names.index(n)


def counts(vendor, models, name):
    """Whether a pass with this model may be called "the flagship works" for this key."""
    if tier(vendor, name) is None:
        return False
    if vendor not in (None, "router", "silicon", "Perplexity"):
        return True
    offers = {norm(m) for m in listed(vendor, models)} & set(HEADLINE)
    return norm(name) in HEADLINE if offers else True


def listed(vendor, models):
    """The names a test may ask for on this key: its own list, or OpenRouter's known flagships."""
    models = [m for m in models or [] if isinstance(m, str)]
    return list(OPENROUTER) if vendor == "router" and not models else models


def pick(vendor, models, closed=()):
    """Flagships this key can be asked about, dearest first."""
    found = [m for m in listed(vendor, models) if tier(vendor, m) is not None and m not in closed
             and ":" not in m]
    # Among spellings of one model the undated, shortest name first.
    return sorted(found, key=lambda m: (tier(vendor, m), len(m), m))
