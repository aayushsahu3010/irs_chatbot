import type { LanguageCode, ResolvedLanguage } from "./types";

export interface UiCopy {
  defaultTitle: string;
  defaultSubtitle: string;
  serviceOnline: string;
  serviceOffline: string;
  serviceChecking: string;
  languageLabel: string;
  languageOptions: Record<LanguageCode, string>;
  newChat: string;
  history: string;
  minimize: string;
  maximize: string;
  restore: string;
  close: string;
  welcomeHeading: string;
  welcomeSubtext: string;
  capabilitiesNote: string;
  categoriesHeading: string;
  suggestedHeading: string;
  backToAllTopics: string;
  snakebiteAvailableNote: string;
  snakebiteUnavailableNote: string;
  incidentInfoNote: string;
  inputPlaceholder: string;
  send: string;
  stop: string;
  micStart: string;
  micStop: string;
  micUnavailable: string;
  micDenied: string;
  micDisclosure: string;
  listeningStatus: string;
  searchingStatus: string;
  cancelledMessage: string;
  networkError: string;
  serviceUnavailableError: string;
  timeoutError: string;
  rateLimitedError: string;
  sourceUnavailableError: string;
  retry: string;
  copy: string;
  copied: string;
  regenerate: string;
  helpful: string;
  notHelpful: string;
  feedbackSaved: string;
  listen: string;
  stopListening: string;
  sourcesLabel: string;
  viewSource: string;
  pageLabel: string;
  supportingExcerpt: string;
  effectiveLabel: string;
  emergencyBannerTitle: string;
  emergencyContacts: string;
  emergencyContactSource: string;
  liveSourceNoticeTitle: string;
  insufficientEvidenceTitle: string;
  verbatimNotice: string;
  followUpHeading: string;
  historyTitle: string;
  historyEmpty: string;
  historyStatelessNote: string;
  deleteConversation: string;
  confirmDelete: string;
  activeFilterPrefix: string;
  clearFilter: string;
  charLimitWarning: string;
  enterHint: string;
  footerNotice: string;
}

const EN_COPY: UiCopy = {
  defaultTitle: "CG Disaster Sahayak",
  defaultSubtitle: "Chhattisgarh Disaster Management",
  serviceOnline: "Service available",
  serviceOffline: "Service temporarily unavailable",
  serviceChecking: "Checking availability…",
  languageLabel: "Language",
  languageOptions: {
    auto: "Auto",
    en: "English",
    hi: "हिन्दी",
    hinglish: "Hinglish",
  },
  newChat: "New conversation",
  history: "Conversation history",
  minimize: "Minimize",
  maximize: "Expand window",
  restore: "Restore window",
  close: "Close",
  welcomeHeading: "How can I assist you today?",
  welcomeSubtext:
    "Ask about disaster preparedness, safety SOPs, and official guidance from approved Chhattisgarh departmental documents.",
  capabilitiesNote:
    "Grounded in verified departmental records with citations. Does not dispatch emergency rescue.",
  categoriesHeading: "Disaster topics",
  suggestedHeading: "Suggested questions",
  backToAllTopics: "All topics",
  snakebiteAvailableNote: "Approved snakebite guidance documents are available.",
  snakebiteUnavailableNote:
    "Snakebite documents are not yet published in this knowledge base; queries will still search approved records.",
  incidentInfoNote:
    "Returns only verified, authorized incident records when published in approved documents.",
  inputPlaceholder: "Ask about flood safety, heat wave, lightning, or approved guidance…",
  send: "Send message",
  stop: "Stop",
  micStart: "Voice input",
  micStop: "Stop voice input",
  micUnavailable: "Voice input is not supported in this browser or context.",
  micDenied: "Microphone permission was denied. Allow microphone access in browser settings or type your question.",
  micDisclosure: "Voice uses your browser's speech recognition to fill text locally before you send.",
  listeningStatus: "Listening… speak clearly",
  searchingStatus: "Searching approved documents…",
  cancelledMessage: "Request cancelled before completion.",
  networkError: "Unable to reach the assistant service. Check your connection and retry.",
  serviceUnavailableError: "The document or inference service is temporarily unavailable. Please try again shortly.",
  timeoutError: "The answer took too long. Please try again.",
  rateLimitedError: "Too many requests sent in a short time. Please wait a moment before retrying.",
  sourceUnavailableError: "An approved source was updated or withdrawn. Please retry your question.",
  retry: "Retry",
  copy: "Copy",
  copied: "Copied",
  regenerate: "Regenerate",
  helpful: "Helpful",
  notHelpful: "Not helpful",
  feedbackSaved: "Feedback recorded",
  listen: "Listen",
  stopListening: "Stop audio",
  sourcesLabel: "Sources",
  viewSource: "View source",
  pageLabel: "Page",
  supportingExcerpt: "Supporting excerpt",
  effectiveLabel: "Effective",
  emergencyBannerTitle: "Emergency guidance notice",
  emergencyContacts: "Emergency contacts",
  emergencyContactSource: "Official emergency directory",
  liveSourceNoticeTitle: "Authorized live source required",
  insufficientEvidenceTitle: "Insufficient verified evidence",
  verbatimNotice: "Approved source excerpts in the original language",
  followUpHeading: "Follow-up suggestions",
  historyTitle: "Recent conversations",
  historyEmpty: "No saved conversations in this browser session yet.",
  historyStatelessNote: "Session cookies are restricted in this embedded view; your current chat stays active until closed or reset.",
  deleteConversation: "Delete conversation",
  confirmDelete: "Delete this saved conversation?",
  activeFilterPrefix: "Topic",
  clearFilter: "Clear topic filter",
  charLimitWarning: "characters remaining",
  enterHint: "Enter to send · Shift+Enter for new line",
  footerNotice: "Answers are grounded strictly in approved documents.",
};

const HI_COPY: UiCopy = {
  defaultTitle: "CG Disaster Sahayak",
  defaultSubtitle: "छत्तीसगढ़ आपदा प्रबंधन सहायक",
  serviceOnline: "सेवा उपलब्ध है",
  serviceOffline: "सेवा अस्थायी रूप से अनुपलब्ध है",
  serviceChecking: "सेवा की स्थिति जाँची जा रही है…",
  languageLabel: "भाषा",
  languageOptions: {
    auto: "Auto",
    en: "English",
    hi: "हिन्दी",
    hinglish: "Hinglish",
  },
  newChat: "नई बातचीत",
  history: "पिछली बातचीत",
  minimize: "छोटा करें",
  maximize: "विंडो बड़ी करें",
  restore: "सामान्य आकार",
  close: "बंद करें",
  welcomeHeading: "आज मैं आपकी क्या सहायता कर सकता हूँ?",
  welcomeSubtext:
    "छत्तीसगढ़ के स्वीकृत विभागीय दस्तावेज़ों से आपदा तैयारी, सुरक्षा दिशानिर्देश और आधिकारिक जानकारी प्राप्त करें।",
  capabilitiesNote:
    "उत्तर केवल स्वीकृत स्रोतों पर आधारित हैं। यह सेवा आपातकालीन बचाव दल नहीं भेजती है।",
  categoriesHeading: "आपदा विषय",
  suggestedHeading: "सुझाए गए प्रश्न",
  backToAllTopics: "सभी विषय",
  snakebiteAvailableNote: "सर्पदंश से संबंधित स्वीकृत दस्तावेज़ उपलब्ध हैं।",
  snakebiteUnavailableNote:
    "सर्पदंश दस्तावेज़ अभी प्रकाशित नहीं हैं; फिर भी स्वीकृत अभिलेखों में खोज की जाएगी।",
  incidentInfoNote:
    "केवल स्वीकृत दस्तावेज़ों में प्रकाशित अधिकृत घटना जानकारी ही दिखाई जाती है।",
  inputPlaceholder: "बाढ़ सुरक्षा, लू, वज्रपात या स्वीकृत मार्गदर्शन के बारे में पूछें…",
  send: "संदेश भेजें",
  stop: "रोकें",
  micStart: "वॉयस इनपुट",
  micStop: "वॉयस इनपुट रोकें",
  micUnavailable: "इस ब्राउज़र या एम्बेडेड दृश्य में वॉयस इनपुट उपलब्ध नहीं है।",
  micDenied: "माइक्रोफ़ोन अनुमति अस्वीकृत हुई। ब्राउज़र सेटिंग्स में अनुमति दें या लिखकर पूछें।",
  micDisclosure: "वॉयस इनपुट भेजने से पहले आपके ब्राउज़र में ही टेक्स्ट तैयार करता है।",
  listeningStatus: "सुन रहा हूँ… स्पष्ट बोलें",
  searchingStatus: "स्वीकृत दस्तावेज़ों में खोजा जा रहा है…",
  cancelledMessage: "अनुरोध पूरा होने से पहले रोक दिया गया।",
  networkError: "सहायक सेवा से संपर्क नहीं हो सका। कृपया पुनः प्रयास करें।",
  serviceUnavailableError: "दस्तावेज़ या उत्तर सेवा अस्थायी रूप से अनुपलब्ध है। कृपया थोड़ी देर बाद प्रयास करें।",
  timeoutError: "उत्तर देने में ज़्यादा समय लगा। कृपया फिर से कोशिश करें।",
  rateLimitedError: "थोड़े समय में बहुत अधिक अनुरोध भेजे गए। कृपया कुछ क्षण प्रतीक्षा करें।",
  sourceUnavailableError: "संबंधित स्रोत दस्तावेज़ अद्यतन या वापस लिया गया है। कृपया प्रश्न पुनः भेजें।",
  retry: "पुनः प्रयास करें",
  copy: "कॉपी करें",
  copied: "कॉपी हो गया",
  regenerate: "पुनः उत्तर प्राप्त करें",
  helpful: "उपयोगी",
  notHelpful: "उपयोगी नहीं",
  feedbackSaved: "प्रतिक्रिया सहेजी गई",
  listen: "सुनें",
  stopListening: "ऑडियो रोकें",
  sourcesLabel: "स्रोत",
  viewSource: "स्रोत देखें",
  pageLabel: "पृष्ठ",
  supportingExcerpt: "सहायक अंश",
  effectiveLabel: "प्रभावी तिथि",
  emergencyBannerTitle: "आपातकालीन सूचना",
  emergencyContacts: "आपातकालीन संपर्क",
  emergencyContactSource: "आधिकारिक आपातकालीन निर्देशिका",
  liveSourceNoticeTitle: "अधिकृत लाइव स्रोत आवश्यक",
  insufficientEvidenceTitle: "पर्याप्त प्रमाण उपलब्ध नहीं",
  verbatimNotice: "स्वीकृत दस्तावेज़ के अंश मूल भाषा में",
  followUpHeading: "आगे के सुझाव",
  historyTitle: "पिछली बातचीत",
  historyEmpty: "इस ब्राउज़र सत्र में अभी कोई सहेजी गई बातचीत नहीं है।",
  historyStatelessNote: "इस एम्बेडेड दृश्य में सत्र कुकी सीमित हैं; आपकी वर्तमान बातचीत विंडो बंद होने तक सुरक्षित रहेगी।",
  deleteConversation: "बातचीत हटाएँ",
  confirmDelete: "क्या आप इस सहेजी गई बातचीत को हटाना चाहते हैं?",
  activeFilterPrefix: "विषय",
  clearFilter: "विषय फ़िल्टर हटाएँ",
  charLimitWarning: "अक्षर शेष",
  enterHint: "भेजने के लिए Enter · नई पंक्ति के लिए Shift+Enter",
  footerNotice: "उत्तर केवल स्वीकृत दस्तावेज़ों पर आधारित हैं।",
};

const HINGLISH_COPY: UiCopy = {
  defaultTitle: "CG Disaster Sahayak",
  defaultSubtitle: "Chhattisgarh Disaster Management",
  serviceOnline: "Service uplabdh hai",
  serviceOffline: "Service abhi uplabdh nahi hai",
  serviceChecking: "Service status check ho raha hai…",
  languageLabel: "Bhasha",
  languageOptions: {
    auto: "Auto",
    en: "English",
    hi: "हिन्दी",
    hinglish: "Hinglish",
  },
  newChat: "Nayi baat-cheet",
  history: "Pichli baat-cheet",
  minimize: "Chhota karein",
  maximize: "Window bada karein",
  restore: "Normal size",
  close: "Band karein",
  welcomeHeading: "Aaj main aapki kya madad kar sakta hoon?",
  welcomeSubtext:
    "Chhattisgarh ke manzoor vibhagiya documents se aapda taiyari, suraksha niyam aur jankari poochein.",
  capabilitiesNote:
    "Jawab sirf verified documents aur citations par aadharit hain. Yeh service emergency rescue dispatch nahi karti.",
  categoriesHeading: "Aapda vishay",
  suggestedHeading: "Sujhaye gaye sawal",
  backToAllTopics: "Sabhi vishay",
  snakebiteAvailableNote: "Saap katne (snakebite) se jude manzoor documents uplabdh hain.",
  snakebiteUnavailableNote:
    "Snakebite documents abhi publish nahi hue hain; phir bhi manzoor records mein search kiya jayega.",
  incidentInfoNote:
    "Sirf manzoor documents mein prakashit adhikrit ghatna jankari hi dikhayi jati hai.",
  inputPlaceholder: "Baadh suraksha, loo, bijli girne ya niyamon ke baare mein poochein…",
  send: "Bhejein",
  stop: "Rokein",
  micStart: "Voice input",
  micStop: "Voice rokein",
  micUnavailable: "Is browser ya embedded view mein voice input uplabdh nahi hai.",
  micDenied: "Microphone permission nahi mili. Browser settings mein allow karein ya type karein.",
  micDisclosure: "Voice input bhejne se pehle aapke browser mein hi text banata hai.",
  listeningStatus: "Sun raha hoon… saaf bolein",
  searchingStatus: "Manzoor documents mein khoja ja raha hai…",
  cancelledMessage: "Request poori hone se pehle rok di gayi.",
  networkError: "Service se sampark nahi ho paya. Kripya dubara koshish karein.",
  serviceUnavailableError: "Document ya answer service abhi uplabdh nahi hai. Thodi der baad try karein.",
  timeoutError: "Jawab mein zyada samay laga. Dobara try karein.",
  rateLimitedError: "Kam samay mein zyada requests bheji gayi hain. Kripya kuch pal ruk kar try karein.",
  sourceUnavailableError: "Srot document update ya wapas liya gaya hai. Kripya sawal dubara bhejein.",
  retry: "Dubara try karein",
  copy: "Copy",
  copied: "Copy ho gaya",
  regenerate: "Naya jawab paayein",
  helpful: "Madadgar",
  notHelpful: "Madadgar nahi",
  feedbackSaved: "Feedback save ho gaya",
  listen: "Sunein",
  stopListening: "Audio rokein",
  sourcesLabel: "Srot (Sources)",
  viewSource: "Document dekhein",
  pageLabel: "Page",
  supportingExcerpt: "Srot ka ansh",
  effectiveLabel: "Laagu tithi",
  emergencyBannerTitle: "Emergency soochna",
  emergencyContacts: "Emergency numbers",
  emergencyContactSource: "Official emergency numbers ki list",
  liveSourceNoticeTitle: "Adhikrit live source zaroori",
  insufficientEvidenceTitle: "Kaafi praman nahi mila",
  verbatimNotice: "Manzoor document ke ansh uski asli bhasha mein",
  followUpHeading: "Agle sujhav",
  historyTitle: "Pichli baat-cheet",
  historyEmpty: "Is browser session mein abhi koi saved baat-cheet nahi hai.",
  historyStatelessNote: "Is embedded view mein session cookies seemit hain; current chat window band hone tak bani rahegi.",
  deleteConversation: "Baat-cheet hatayein",
  confirmDelete: "Kya aap is saved baat-cheet ko hatana chahte hain?",
  activeFilterPrefix: "Vishay",
  clearFilter: "Filter hatayein",
  charLimitWarning: "akshar baaki",
  enterHint: "Bhejne ke liye Enter · Nayi line ke liye Shift+Enter",
  footerNotice: "Jawab sirf manzoor kiye gaye documents par aadharit hain.",
};

export function resolveUiLanguage(code: LanguageCode): ResolvedLanguage {
  if (code === "hi" || code === "hinglish" || code === "en") {
    return code;
  }
  return "en";
}

export function getUiCopy(code: LanguageCode): UiCopy {
  const resolved = resolveUiLanguage(code);
  if (resolved === "hi") return HI_COPY;
  if (resolved === "hinglish") return HINGLISH_COPY;
  return EN_COPY;
}
