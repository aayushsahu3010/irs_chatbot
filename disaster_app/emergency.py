"""Rule-based emergency routing and an official, display-approved contact registry."""

import re
from dataclasses import dataclass
from unicodedata import normalize

from .language import language


OFFICIAL_DIRECTORY = "https://cmhelpline.cg.gov.in/Home/ContactUs"


@dataclass(frozen=True)
class Contact:
    number: str
    labels: tuple[str, str, str]
    source_url: str = OFFICIAL_DIRECTORY
    approval_status: str = "approved"
    verified_on: str = "2026-12-17"


CONTACTS = {
    "emergency": Contact("112", ("Integrated Emergency Response", "एकीकृत आपातकालीन सेवा", "Emergency response")),
    "ambulance": Contact("108", ("Emergency Ambulance", "आपातकालीन एम्बुलेंस", "Emergency ambulance")),
    "fire": Contact("101", ("Fire and Rescue", "अग्निशमन एवं बचाव", "Fire aur rescue")),
    "state": Contact("1070", ("State Disaster Control Room", "राज्य आपदा नियंत्रण कक्ष", "Rajya aapda control room")),
    "district": Contact("1077", ("District Disaster Control Room", "जिला आपदा नियंत्रण कक्ष", "Zila aapda control room")),
    "electricity": Contact("1912", ("Electricity Department", "विद्युत विभाग", "Bijli vibhag")),
    "animal": Contact("1962", ("Veterinary Ambulance", "पशु चिकित्सा एम्बुलेंस", "Pashu ambulance")),
    "highway": Contact("1033", ("National Highway Assistance", "राष्ट्रीय राजमार्ग सहायता", "National highway madad")),
}

GUIDANCE = {
    "en": (
        "Call for help now. Tell the operator your exact location and what happened. If anyone is injured or trapped, tell them that too.",
        "Tell the operator your exact location and what happened.",
        "What happened, and where are you? You can call before replying here.",
        "Use the relevant contact below.",
    ),
    "hi": (
        "अभी मदद के लिए कॉल करें। ऑपरेटर को अपना सही स्थान और क्या हुआ बताएं। कोई घायल या फंसा है, तो यह भी बताएं।",
        "ऑपरेटर को अपना सही स्थान और क्या हुआ बताएं।",
        "क्या हुआ और आप कहां हैं? यहां जवाब देने से पहले कॉल कर सकते हैं।",
        "नीचे दिए गए संबंधित नंबर पर कॉल करें।",
    ),
    "hinglish": (
        "Abhi madad ke liye call karein. Operator ko apni exact location aur kya hua batayein. Koi ghayal ya phansa hai, to woh bhi batayein.",
        "Operator ko apni exact location aur kya hua batayein.",
        "Kya hua aur aap kahan hain? Yahan jawab dene se pehle call kar sakte hain.",
        "Neeche diye gaye sambandhit number par call karein.",
    ),
}
LANG_INDEX = {"en": 0, "hi": 1, "hinglish": 2}

SIGNALS = {
    "medical": re.compile(
        r"\b(?:snake\s*bit(?:e|ten)?|bitten by a snake|heat\s*stroke|unconscious|not breathing|"
        r"ca(?:nnot|n't) breathe|difficulty breathing|severe bleeding|chest pain|injured|"
        r"medical emergency|medical (?:help|assistance)|need (?:a )?doctor|"
        r"ambulance|behosh|saans\s+nahi|saa?n?p\s+(?:ne\s+)?kaa?t\w*|loo lag|karan[t]? lag|"
        r"(?:electric|electrical) shock|electrocut\w*|current lag)\b|"
        r"स[ाँां]+प.{0,14}काट|सर्पदंश|बेहोश|स[ााँं]+स नहीं|लू लग|करंट लग|सीने में दर्द|एम्बुलेंस|"
        r"चिकित्सा सहायता|मेडिकल मदद|डॉक्टर की मदद|घायल"
    ),
    "flood": re.compile(r"\b(?:flood(?:ed|ing)?|floodwater|baadh|badh)\b|बाढ़|बाढ़|जलभराव"),
    "water": re.compile(r"\b(?:drown\w*|doob\w*|dub raha)\b|डूब"),
    "fire": re.compile(r"\b(?:fire|burning (?:house|building)|aag)\b|आग|अग्निशमन|दमकल"),
    "lightning": re.compile(r"\b(?:lightning|bijli gir\w*|vajrapat)\b|वज्रपात|बिजली (?:गिर|की चपेट)"),
    "electricity": re.compile(
        r"\b(?:electric(?:ity|al)?|electrocut\w*|power lines?|live wires?|fallen wires?|"
        r"bijli ka taar|taar gir\w*|karant|current lag)\b|करंट|बिजली का तार|विद्युत|बिजली के तार"
    ),
    "disaster": re.compile(r"\b(?:earthquake|landslide|building collapse|bhukamp)\b|भूकंप|भूस्खलन|इमारत गिर"),
    "state": re.compile(r"\bstate\s+(?:disaster\s+)?(?:control room|helpline)\b|राज्य आपदा"),
    "district": re.compile(r"\bdistrict\s+(?:disaster\s+)?(?:control room|helpline)\b|जिला आपदा|जिला नियंत्रण"),
    "animal": re.compile(
        r"\b(?:vet(?:erinary)?|animal|pet|cow|cattle|dog|cat|goat|gaay|gai|kutta|pashu)\b|पशु|गाय|कुत्ता|बकरी"
    ),
    "highway": re.compile(r"\b(?:national highway|highway|nh\s*-?\s*\d+|rajmarg)\b|राष्ट्रीय राजमार्ग|हाईवे"),
}

INFORMATIONAL = re.compile(
    r"\b(?:what (?:is|are) (?:the )?(?:symptoms|causes|precautions)|how to (?:prevent|avoid|prepare)|"
    r"what (?:should|to) (?:i |we )?do if|what if|if (?:someone|a person|i)|hypothetical|"
    r"training (?:module|guide)|approved (?:documents|guides?)|document says|"
    r"at risk of|bachav|bachne|savdhani|lakshan|agar)\b|बचाव|बचने|सावधानि|लक्षण|अगर|यदि|दस्तावेज"
)
REQUEST = re.compile(
    r"\b(?:help (?:me|us|now)|(?:this is|i have) an emergency|urgent rescue|rescue (?:me|us|now)|need (?:help|rescue|medical help|"
    r"(?:an? )?ambulance|(?:a )?doctor|medical assistance)|send (?:help|an ambulance)|call (?:an )?ambulance|"
    r"medical (?:help|assistance) (?:needed|required)|madad chahiye|ambulance chahiye|bachao|"
    r"rescue chahiye|jaldi madad|medical help chahiye)\b|"
    r"बचाओ|तुरंत मदद|मदद चाहिए|एम्बुलेंस (?:चाहिए|भेजो|बुलाओ)|चिकित्सा सहायता चाहिए"
)
ACTIVE = re.compile(
    r"\b(?:trapped|stuck in (?:floodwater|a flood|water)|drown\w*|just (?:happened|bit|collapsed)|"
    r"caught fire|fire in (?:my|our|the)|"
    r"on fire|aag lag\w*|ph?ans\w*|ph?as[aei]|fas (?:gaya|gaye|gayi)|doob\w*|dub raha|"
    r"hit by lightning|struck by lightning|lightning (?:hit|struck)|bijli (?:giri|gir (?:gayi|gai))|"
    r"collapsed|injured|not breathing|unconscious|accident happened|accident ho|car crash|"
    r"water (?:is rising|entered)|pani ghus|broke down|breakdown|karan[t]? lag\w*|"
    r"live wire (?:fell|down|on)|behosh)\b|"
    r"फंसे|फँसे|फंस|फँस|डूब|आग लग|बिजली गिरी|वज्रपात हुआ|घायल|बेहोश|गिर गया|हादसा हुआ|"
    r"करंट लग|काट लिया|पानी घुस"
)
HEALTH_EVENT = re.compile(
    r"\b(?:someone|person|my|our|he|she|me|child|father|mother|i am|i have|just|"
    r"mujhe|mere|meri|kisi|bacha|bachcha|abhi|ho gaya|lag gayi)\b|"
    r"मुझे|मेरे|मेरी|किसी|बच्च|व्यक्ति|लग गई|लग गया|हो गया|काटा है"
)
CONTACT_REQUEST = re.compile(
    r"\b(?:numbers?|helpline|phone|who (?:should|do) (?:i|we) call|kisko call|kise phone|kaun sa number)\b|"
    r"नंबर|नम्बर|हेल्पलाइन|किसे फोन|किसको फोन|किसे कॉल"
)
CEASED = re.compile(
    r"\b(?:no one (?:is |was )?(?:hurt|injured|trapped)|no (?:injuries|emergency)|"
    r"not (?:an? )?emergency|last year|months? ago)\b|कोई घायल नहीं|आपात स्थिति नहीं"
)
ROMAN = re.compile(r"\b(?:mujhe|mere|meri|kisi|kaata|behosh|madad|gayi|chahiye|phansa|doob|bachao|aag|baadh|bijli|gai|lag)\b")
GENERIC_MEDICAL = re.compile(r"\b(?:medical (?:emergency|help|assistance)|ambulance|need (?:a )?doctor)\b|एम्बुलेंस|चिकित्सा सहायता|मेडिकल मदद|डॉक्टर की मदद")
ANIMAL_DISTRESS = re.compile(r"\b(?:sick|wounded|in distress|bimar)\b|बीमार|घायल")
HUMAN_PATIENT = re.compile(r"\b(?:father|mother|brother|sister|child|person|people|someone|bhai|behen|insaan)\b|पिता|माता|बच्च|व्यक्ति")
BREAKDOWN = re.compile(r"\b(?:broke down|breakdown|puncture|punctured tyre)\b|गाड़ी खराब")
EDUCATIONAL_REQUEST = re.compile(
    r"\b(?:help (?:me|us) (?:understand|learn|prepare|study)|help with (?:a |my )?(?:presentation|homework|"
    r"preparedness plan)|for (?:a |my )?(?:training exercise|school project|presentation))\b"
)


def _signals(text):
    return {name for name, pattern in SIGNALS.items() if pattern.search(text)}


def _contact_keys(tags, urgent, text):
    if not urgent and tags.intersection({"state", "district"}):
        return tuple(key for key in ("state", "district") if key in tags)
    if ("animal" in tags and not HUMAN_PATIENT.search(text)
            and not tags.intersection({"fire", "water", "flood", "highway"})):
        return ("animal",)
    if "fire" in tags:
        if not urgent:
            return ("fire",)
        return ("fire", "emergency", "ambulance") if "medical" in tags else ("fire", "emergency")
    if "water" in tags:
        return ("emergency", "ambulance")
    if "electricity" in tags:
        if not urgent:
            return ("electricity",)
        return ("ambulance", "emergency", "electricity") if "medical" in tags else ("electricity", "emergency")
    if "highway" in tags:
        if not urgent or ("medical" not in tags and BREAKDOWN.search(text)):
            return ("highway",)
        return ("ambulance", "emergency", "highway") if "medical" in tags else ("highway", "emergency")
    if "medical" in tags or ("lightning" in tags and urgent):
        return ("ambulance", "emergency") if urgent else ("ambulance",)
    if "flood" in tags or "disaster" in tags:
        return ("emergency", "district")
    if "state" in tags or "district" in tags:
        return tuple(key for key in ("state", "district") if key in tags)
    return ("emergency",)


def emergency_response(question, preferred, previous=""):
    """Identify a direct request or an ongoing incident without a network call."""
    text = normalize("NFC", question.casefold().replace("’", "'"))
    # A reported incident after a contrast is more relevant than earlier background.
    clauses = re.split(r"\b(?:but|lekin|magar)\b|लेकिन|मगर", text)
    latest = clauses[-1]
    if len(clauses) > 1 and (ACTIVE.search(latest) or REQUEST.search(latest)):
        text = latest
    tags = _signals(text)
    request = bool(REQUEST.search(text))
    active = bool(ACTIVE.search(text))
    informational = bool(INFORMATIONAL.search(text))
    wants_contact = CONTACT_REQUEST.search(text) and bool(tags or re.search(r"\b(?:emergency|rescue)\b|आपात", text))
    if not wants_contact and not active and EDUCATIONAL_REQUEST.search(text):
        return None
    if not wants_contact and not request and informational:
        return None
    if not wants_contact and not request and CEASED.search(text) and not _signals(CEASED.sub("", text)):
        return None

    medical_event = "medical" in tags and bool(HEALTH_EVENT.search(text))
    urgent = request or active or medical_event or ("animal" in tags and bool(ANIMAL_DISTRESS.search(text)))
    if not urgent and not wants_contact:
        # An explicit request such as "medical help" needs a response even without symptoms.
        urgent = bool(re.fullmatch(
            r"(?:medical (?:help|assistance)|ambulance|चिकित्सा सहायता|एम्बुलेंस)(?: please)?[.!?\s]*", text
        ))
    if not urgent and not wants_contact:
        return None

    if request and not tags and previous:
        tags = _signals(previous.splitlines()[-1].casefold())
    lang = language(question, preferred)
    if preferred == "auto" and lang == "en" and ROMAN.search(text):
        lang = "hinglish"
    initial, location, followup, directory = GUIDANCE[lang]
    keys = _contact_keys(tags, urgent, text)
    if keys == ("animal",):
        initial = location
    contacts = []
    for key in keys:
        contact = CONTACTS[key]
        if contact.approval_status == "approved":
            contacts.append({"number": contact.number, "label": contact.labels[LANG_INDEX[lang]],
                             "source_url": contact.source_url})
    result = {"status": "emergency_guidance", "language": lang, "answer": initial if urgent else directory,
              "emergency_contacts": contacts, "sources": []}
    specific_medical = SIGNALS["medical"].search(GENERIC_MEDICAL.sub("", text))
    if urgent and "medical" in tags and not active and not specific_medical and keys[0] != "animal":
        result["emergency_followup"] = followup
    return result
