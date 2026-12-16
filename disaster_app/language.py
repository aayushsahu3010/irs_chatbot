import re
import unicodedata

LANGUAGES = {"auto", "en", "hi", "hinglish"}
ALIASES = {
    "flood": ("flood", "बाढ़", "बाढ़", "baadh", "badh"),
    "drought": ("drought", "सूखा", "sukha", "sookha"),
    "heat-wave": ("heat wave", "heatwave", "लू", "loo"),
    "cold-wave": ("cold wave", "coldwave", "शीतलहर", "शीत लहर", "sheet lahar"),
    "thunderstorm": ("thunderstorm", "आंधी", "आँधी", "aandhi"),
    "lightning": ("lightning", "वज्रपात", "आकाशीय बिजली", "vajrapat", "bijli girna", "bijli girne"),
    "snakebite": ("snakebite", "सर्पदंश", "snake bite", "साँप का काटना", "saap kaat"),
    "general": ("safety guidelines", "preparedness", "disaster safety", "आपदा सुरक्षा", "बचाव"),
}
ROMAN_HINDI = {"kya", "kaise", "kitna", "kitne", "hai", "hain", "mein", "kab", "batao",
               "baadh", "sookha", "aandhi", "vajrapat", "isse", "bachne", "chahiye"}
EMERGENCY = re.compile(
    r"\b(?:help now|urgent rescue|trapped|unconscious|bacha[o]+|rescue now|snake bit me|saap ne kaata)\b"
    r"|फँस|फंस|बचाओ|बेहोश|तुरंत मदद", re.IGNORECASE
)
FOLLOWUP = re.compile(
    r"\b(?:its|their|those|that|them|what about|isse|uske|iske|in hindi|in english|in hinglish)\b"
    r"|इसके|उसके|इससे|उससे|हिंदी में|अंग्रेज़ी में", re.IGNORECASE
)
LANGUAGE_SWITCH = {
    "hi": re.compile(r"\b(?:in hindi|hindi mein)\b|(?:हिंदी|हिन्दी) में", re.I),
    "en": re.compile(r"\b(?:in english|english mein)\b|अंग्रेज़ी में", re.I),
    "hinglish": re.compile(r"\b(?:in hinglish|hinglish mein|roman hindi)\b|हिंग्लिश में", re.I),
}


def search_intent(question, hazard=None):
    """Clarify common hazard wording while preserving the user's language choice."""
    if hazard == "lightning" or (
        hazard is None and re.search(r"\b(?:prevent|avoid|survive)\s+lighting\b", question, re.I)
    ):
        question = re.sub(r"\blighting\b", "lightning", question, flags=re.I)
    if re.fullmatch(r"how\s+to\s+prevent\s+lightning[?\s]*", question, re.I):
        question = "What precautions does the approved lightning guide recommend?"
    question = re.sub(
        r"^(?:heat\s*wave|loo)\s+(?:ke\s+(?:time|samay)|mein)\s+"
        r"bah[ae]r\s+kaam\s+karne\s+wal\w*\s+ke\s+liye\s+kya\s+"
        r"(?:precautions|savdhani)(?:\s+bataye\s+gaye\s+hain)?[?\s]*$",
        "What heat wave precautions does the approved guide recommend for outdoor workers?",
        question, flags=re.I,
    )
    question = re.sub(r"\bbah[ae]r\s+kaam\s+karne\s+wal\w*\b", "outdoor workers", question, flags=re.I)
    return question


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


def resolve_followup(question, previous, preferred):
    lang = language(question, preferred)
    switch = next((code for code, pattern in LANGUAGE_SWITCH.items() if pattern.search(question)), None)
    if preferred == "auto" and switch:
        lang = switch
    if previous and switch:
        words = set(re.findall(r"[a-z]+", question.lower()))
        if words <= {"give", "the", "answer", "in", "hindi", "english", "hinglish", "roman",
                     "say", "it", "please", "mein", "batao", "tell", "me", "translate"}:
            return previous, lang
    if previous and FOLLOWUP.search(question):
        return f"{previous}\n{question}", lang
    return question, lang
