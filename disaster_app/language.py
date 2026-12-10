import re
import unicodedata

LANGUAGES = {"auto", "en", "hi", "hinglish"}
ALIASES = {
    "flood": ("flood", "बाढ़", "बाढ़", "baadh", "badh"),
    "drought": ("drought", "सूखा", "sukha", "sookha"),
    "heat-wave": ("heat wave", "heatwave", "लू", "loo"),
    "cold-wave": ("cold wave", "coldwave", "शीतलहर", "शीत लहर", "sheet lahar"),
    "thunderstorm": ("thunderstorm", "आंधी", "आँधी", "aandhi"),
    "lightning": ("lightning", "वज्रपात", "आकाशीय बिजली", "vajrapat", "bijli girna"),
}
ROMAN_HINDI = {"kya", "kaise", "kitna", "kitne", "hai", "hain", "mein", "kab", "batao",
               "baadh", "sookha", "aandhi", "vajrapat"}
EMERGENCY = re.compile(
    r"\b(?:help now|urgent rescue|trapped|unconscious|right now|bacha[o]+|rescue now)\b"
    r"|फँस|फंस|बचाओ|बेहोश|तुरंत मदद", re.IGNORECASE
)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", text).translate(str.maketrans("०१२३४५६७८९", "0123456789"))
    return " ".join(text.split())


def language(text: str, preferred: str = "auto") -> str:
    if preferred not in LANGUAGES:
        raise ValueError("Invalid language mode")
    if preferred != "auto":
        return preferred
    if re.search(r"[\u0900-\u097f]", text):
        return "hi"
    return "hinglish" if ROMAN_HINDI.intersection(re.findall(r"[a-z]+", text.lower())) else "en"


def variants(query: str) -> list[str]:
    query = normalize(query)
    lower = query.casefold()
    expansions = []
    for names in ALIASES.values():
        if any(re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", lower) for name in names):
            expansions.extend((names[0], names[1]))
    return [query, query + " " + " ".join(dict.fromkeys(expansions))] if expansions else [query]
