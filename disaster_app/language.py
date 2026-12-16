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
HAZARD_TERMS = (
    "flood", "drought", "heatwave", "coldwave", "thunderstorm", "lightning", "snakebite"
)
EMERGENCY = re.compile(
    r"\b(?:help now|urgent rescue|trapped|unconscious|bacha[o]+|rescue now|snake bit me|saap ne kaata)\b"
    r"|फँस|फंस|बचाओ|बेहोश|तुरंत मदद", re.IGNORECASE
)
FOLLOWUP = re.compile(
    r"\b(?:its|their|those|that|them|what about|isse|uske|iske|in hindi|in english|in hinglish)\b"
    r"|^(?:aur\b|और\s+)|इसके|उसके|इससे|उससे|हिंदी में|अंग्रेज़ी में", re.IGNORECASE
)
LANGUAGE_SWITCH = {
    "hi": re.compile(r"\b(?:in hindi|hindi mein)\b|(?:हिंदी|हिन्दी) में", re.I),
    "en": re.compile(r"\b(?:in english|english mein)\b|अंग्रेज़ी में", re.I),
    "hinglish": re.compile(r"\b(?:in hinglish|hinglish mein|roman hindi)\b|हिंग्लिश में", re.I),
}


def one_typo(word, term):
    """Match one insertion, deletion, substitution or adjacent transposition."""
    if abs(len(word) - len(term)) > 1:
        return False
    if len(word) != len(term):
        shorter, longer = sorted((word, term), key=len)
        return any(longer[:i] + longer[i + 1:] == shorter for i in range(len(longer)))
    differences = [i for i, (left, right) in enumerate(zip(word, term)) if left != right]
    if len(differences) == 1:
        return True
    if len(differences) == 2:
        first, second = differences
        return second == first + 1 and word[first:second + 1] == term[first:second + 1][::-1]
    return False


def correct_hazard_typos(question):
    def replace(match):
        original = match.group()
        word = original.lower()
        if word in HAZARD_TERMS or word in {"lighting", "lightening", "floor", "blood"}:
            return original
        candidates = [term for term in HAZARD_TERMS if one_typo(word, term)]
        return candidates[0] if len(candidates) == 1 else original

    return re.sub(r"\b[a-z]{5,16}\b", replace, question, flags=re.I)


def search_intent(question, hazard=None):
    """Clarify common hazard wording while preserving the user's language choice."""
    question = re.sub(r"\b(?:lightinig|lightining)\b",
                      "lightning", question, flags=re.I)
    question = correct_hazard_typos(question)
    if hazard == "lightning" or (
        hazard is None and re.search(r"\b(?:prevent|avoid|survive)\s+lighting\b", question, re.I)
    ):
        question = re.sub(r"\blighting\b", "lightning", question, flags=re.I)
    if re.fullmatch(r"how\s+to\s+prevent\s+lightning[?\s]*", question, re.I):
        question = "What precautions does the approved lightning guide recommend?"
    elif re.fullmatch(r"tell me about\s+lightning[?\s]*", question, re.I):
        question = "What precautions does the approved lightning guide recommend for someone outdoors?"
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


def question_topics(question):
    return [
        topic for topic, aliases in ALIASES.items() if topic != "general"
        and any(re.search(r"(?<!\w)" + re.escape(alias) + r"(?!\w)", question, re.I)
                for alias in aliases)
    ]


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
    history = previous.splitlines()
    for index in range(len(history) - 1, -1, -1):
        if question_topics(history[index]):
            history = history[index:]
            break
    context = "\n".join(history)
    if context and switch:
        words = set(re.findall(r"[a-z]+", question.lower()))
        if words <= {"give", "the", "answer", "in", "hindi", "english", "hinglish", "roman",
                     "say", "it", "please", "mein", "batao", "tell", "me", "translate"}:
            return context, lang
    if context and FOLLOWUP.search(question) and not question_topics(question):
        if preferred == "auto" and switch is None and lang == "en":
            lang = language(history[0])
        return f"{context}\n{question}", lang
    return question, lang
