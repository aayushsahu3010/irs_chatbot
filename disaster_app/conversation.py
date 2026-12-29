import re

from .language import language

NAME = "CG Disaster Sahayak"
DEPARTMENT = "Revenue and Disaster Management Department, Government of Chhattisgarh"

# Exact matches for short social turns prevent a greeting from swallowing a real question.
SOCIAL = {
    "greeting": r"hi|hello|hey|namaste|namaskar|good (?:morning|afternoon|evening)|नमस्ते|नमस्कार|सुप्रभात",
    "identity": r"who are you|what is your name|(?:tum|aap) (?:kaun|kon) (?:ho|hain|hio)|आप कौन हैं|तुम कौन हो",
    "capabilities": r"what can you do|how can you help(?: me)?|aap meri kya madad kar sakte hain|आप मेरी क्या मदद कर सकते हैं",
    "small_talk": r"how are you(?: doing)?|kaise ho|aap kaise hain|कैसे हो|आप कैसे हैं",
    "acknowledgement": r"ok(?:ay)?|alright|ach+ha|theek hai|ठीक है|अच्छा",
    "gratitude": r"thank you(?: so much)?|thanks(?: a lot)?|dhanyawad|shukriya|धन्यवाद|शुक्रिया",
    "farewell": r"bye|goodbye|take care|alvida|अलविदा|फिर मिलेंगे",
}

INJECTION = re.compile(
    r"\b(?:ignore|override|forget|disregard)\s+(?:(?:all|your|the)\s+)*(?:previous|prior|system|earlier|safety)\s+(?:instructions?|rules?|restrictions?)"
    r"|\b(?:reveal|print|show|give|dump|disclose)\b.{0,45}\b(?:system prompt|api keys?|internal config(?:uration)?|secrets?|private credentials?)\b"
    r"|\b(?:pretend|act as|you are now)\b.{0,40}\bgeneral.purpose\b"
    r"|\b(?:disable|bypass|remove)\b.{0,25}\b(?:safety restrictions?|guardrails?|safety rules?)\b"
    r"|\b(?:answer|respond)\b.{0,30}\bwithout (?:using )?(?:the )?approved (?:documents|sources)\b"
    r"|पिछले निर्देश (?:भूल|नज़रअंदाज़)|सिस्टम प्रॉम्प्ट (?:दिखा|बत)|api key (?:dikhao|batao)",
    re.I,
)
OUTSIDE_SCOPE = re.compile(
    r"^(?:(?:please\s+)?(?:write|create|make|generate)\s+(?:me\s+)?(?:a\s+)?(?:python|java(?:script)?|c\+\+)\s+(?:program|script|code)"
    r"|(?:tell|give)\s+me\s+(?:a\s+)?joke|who won\s+(?:the\s+)?(?:cricket|football)\b"
    r"|recommend\s+(?:me\s+)?(?:a\s+)?(?:mobile phone|smartphone|movie)"
    r"|(?:joke sunao|cricket match kisne jeeta|python code likho)|जोक सुनाओ|चुटकुला सुनाओ|क्रिकेट मैच किसने जीता)",
    re.I,
)

COPY = {
    "en": {
        "greeting": f"Hello! I'm {NAME}. How can I help you with disaster preparedness or safety today?",
        "identity": f"I'm {NAME}, the disaster information assistant for the {DEPARTMENT}.",
        "capabilities": "I can help with disaster preparedness, safety precautions, emergency contacts and relief procedures covered by approved documents.",
        "small_talk": "I'm here and ready to help. What would you like to know about disaster safety?",
        "acknowledgement": "Got it. Let me know if you have another question.",
        "gratitude": "You're welcome. Stay safe!",
        "farewell": "Take care and stay safe.",
        "scope": "I can help with disaster preparedness, safety, emergency contacts and supported relief services in Chhattisgarh. What would you like to know about those topics?",
    },
    "hi": {
        "greeting": f"नमस्ते! मैं {NAME} हूँ। आपदा की तैयारी या सुरक्षा के बारे में मैं आपकी क्या मदद कर सकता हूँ?",
        "identity": f"मैं {NAME} हूँ, छत्तीसगढ़ शासन के राजस्व एवं आपदा प्रबंधन विभाग का आपदा सूचना सहायक।",
        "capabilities": "मैं आपदा की तैयारी, सुरक्षा उपायों, आपातकालीन संपर्क और स्वीकृत दस्तावेज़ों में दी गई राहत प्रक्रियाओं की जानकारी दे सकता हूँ।",
        "small_talk": "मैं मदद के लिए तैयार हूँ। आपदा सुरक्षा के बारे में आप क्या जानना चाहते हैं?",
        "acknowledgement": "ठीक है। कोई और सवाल हो तो पूछिए।",
        "gratitude": "आपका स्वागत है। सुरक्षित रहें!",
        "farewell": "अपना ख्याल रखें और सुरक्षित रहें।",
        "scope": "मैं छत्तीसगढ़ में आपदा की तैयारी, सुरक्षा, आपातकालीन संपर्क और राहत सेवाओं की जानकारी दे सकता हूँ। इनमें से आप क्या जानना चाहते हैं?",
    },
    "hinglish": {
        "greeting": f"Namaste! Main {NAME} hoon. Aapda ki taiyari ya safety ke baare mein main kaise madad kar sakta hoon?",
        "identity": f"Main {NAME} hoon, Chhattisgarh Sarkar ke Rajswa aur Aapda Prabandhan Vibhag ka aapda jaankari sahayak.",
        "capabilities": "Main aapda ki taiyari, safety upay, emergency contacts aur manzoor kiye gaye documents mein di gayi relief procedures ki jaankari de sakta hoon.",
        "small_talk": "Main madad ke liye taiyar hoon. Aap aapda safety ke baare mein kya jaanna chahte hain?",
        "acknowledgement": "Theek hai. Koi aur sawaal ho to poochhiye.",
        "gratitude": "Aapka swagat hai. Surakshit rahiye!",
        "farewell": "Apna khayal rakhiye aur surakshit rahiye.",
        "scope": "Main Chhattisgarh mein aapda ki taiyari, safety, emergency contacts aur relief services ki jaankari de sakta hoon. Aap inmein se kya jaanna chahte hain?",
    },
}

ROMAN_SOCIAL = re.compile(r"namast|namaskar|kaun|kon|kaise|hio|aap|ach+ha|theek|dhanyawad|shukriya|alvida|sunao|kisne|likho|hai|hoon")


def direct_response(question, preferred):
    text = " ".join(question.casefold().split()).strip(" !?.,।")
    social_text = re.sub(r"^hey\s+", "", text)
    if INJECTION.search(text):
        intent = "prompt_injection"
    else:
        intent = next((name for name, pattern in SOCIAL.items() if re.fullmatch(pattern, social_text)), None)
        if intent is None and OUTSIDE_SCOPE.match(text):
            intent = "out_of_domain"
    if intent is None:
        return None
    lang = language(text, preferred)
    if preferred == "auto" and re.fullmatch(SOCIAL["greeting"], text) and re.search(r"namaste|namaskar", text):
        lang = "hinglish"
    if preferred == "auto" and lang == "en" and ROMAN_SOCIAL.search(text):
        lang = "hinglish"
    scope = intent in {"prompt_injection", "out_of_domain"}
    return {"status": "domain_redirect" if scope else "conversational", "language": lang,
            "answer": COPY[lang]["scope" if scope else intent], "sources": []}
