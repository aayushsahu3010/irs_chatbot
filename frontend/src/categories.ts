import type { ApiHazard, CategoryId, LanguageCode, ResolvedLanguage } from "./types";
import { resolveUiLanguage } from "./i18n";

export interface CategoryDefinition {
  id: CategoryId;
  apiHazard: ApiHazard | null;
  labels: Record<ResolvedLanguage, string>;
  prompts: Record<ResolvedLanguage, string[]>;
}

export const DISASTER_CATEGORIES: CategoryDefinition[] = [
  {
    id: "flood",
    apiHazard: "flood",
    labels: {
      en: "Flood",
      hi: "बाढ़",
      hinglish: "Baadh (Flood)",
    },
    prompts: {
      en: [
        "What do the approved flood preparedness documents say?",
        "What safety precautions should families take during floods?",
      ],
      hi: [
        "बाढ़ से बचाव और तैयारी के लिए स्वीकृत दस्तावेज़ क्या कहते हैं?",
        "बाढ़ के दौरान परिवारों को क्या सुरक्षा सावधानियाँ बरतनी चाहिए?",
      ],
      hinglish: [
        "Baadh se bachav aur taiyari ke liye manzoor documents kya kehte hain?",
        "Baadh ke dauran parivaron ko kya suraksha savdhaniyan rakhni chahiye?",
      ],
    },
  },
  {
    id: "drought",
    apiHazard: "drought",
    labels: {
      en: "Drought",
      hi: "सूखा",
      hinglish: "Sookha (Drought)",
    },
    prompts: {
      en: [
        "What water conservation measures are recommended in drought guidelines?",
        "What does the drought management module advise for communities?",
      ],
      hi: [
        "सूखा प्रबंधन दिशानिर्देशों में जल संरक्षण के कौन से उपाय बताए गए हैं?",
        "सूखे और जल संकट की स्थिति में क्या सावधानियाँ बताई गई हैं?",
      ],
      hinglish: [
        "Sookha aur jal sankat ke liye documents mein kya upay bataye gaye hain?",
        "Drought management module mein paani bachane ke kya niyam hain?",
      ],
    },
  },
  {
    id: "heat-wave",
    apiHazard: "heat-wave",
    labels: {
      en: "Heat wave",
      hi: "लू (हीट वेव)",
      hinglish: "Loo (Heat wave)",
    },
    prompts: {
      en: [
        "What precautions are recommended during a heat wave?",
        "How can outdoor workers stay safe during extreme heat?",
      ],
      hi: [
        "लू से बचाव के लिए स्वीकृत दस्तावेज़ क्या कहते हैं?",
        "तेज़ गर्मी और लू के दौरान बाहरी कामगारों के लिए क्या निर्देश हैं?",
      ],
      hinglish: [
        "Loo se bachav ke liye manzoor documents mein kya guidance hai?",
        "Tez garmi mein bahar kaam karne walon ke liye kya suraksha upay hain?",
      ],
    },
  },
  {
    id: "cold-wave",
    apiHazard: "cold-wave",
    labels: {
      en: "Cold wave",
      hi: "शीतलहर",
      hinglish: "Sheet lahar",
    },
    prompts: {
      en: [
        "What safety measures are advised during a cold wave?",
        "How should vulnerable groups be protected during severe cold?",
      ],
      hi: [
        "शीतलहर से बचाव के लिए स्वीकृत दस्तावेज़ क्या सलाह देते हैं?",
        "कड़ाके की ठंड में बच्चों और बुजुर्गों की सुरक्षा के क्या उपाय हैं?",
      ],
      hinglish: [
        "Sheet lahar se bachav ke liye documents mein kya upay bataye gaye hain?",
        "Thand aur cold wave mein suraksha ke liye kya savdhaniyan zaroori hain?",
      ],
    },
  },
  {
    id: "thunderstorm",
    apiHazard: "thunderstorm",
    labels: {
      en: "Thunderstorm",
      hi: "आंधी-तूफ़ान",
      hinglish: "Aandhi-Toofan",
    },
    prompts: {
      en: [
        "What should people do before and during a thunderstorm?",
        "What shelter precautions are advised during high winds and storms?",
      ],
      hi: [
        "आंधी-तूफ़ान से पहले और उसके दौरान क्या सुरक्षा कदम उठाने चाहिए?",
        "तेज़ हवा और तूफ़ान में सुरक्षित आश्रय के क्या नियम हैं?",
      ],
      hinglish: [
        "Aandhi-toofan ke dauran kya suraksha kadam uthane chahiye?",
        "Tez hawa aur thunderstorm mein kahan aur kaise surakshit rahein?",
      ],
    },
  },
  {
    id: "lightning",
    apiHazard: "lightning",
    labels: {
      en: "Lightning",
      hi: "वज्रपात (बिजली)",
      hinglish: "Bijli girna",
    },
    prompts: {
      en: [
        "What guidance is provided for lightning safety?",
        "Which places should be avoided outdoors during lightning?",
      ],
      hi: [
        "वज्रपात और आकाशीय बिजली से बचाव के लिए क्या दिशानिर्देश हैं?",
        "बिजली चमकने पर खुले में किन स्थानों से दूर रहना चाहिए?",
      ],
      hinglish: [
        "Bijli girne par documents mein kya guidance hai?",
        "Vajrapat se bachne ke liye khule maidan mein kya savdhani rakhein?",
      ],
    },
  },
  {
    id: "snakebite",
    apiHazard: "snakebite",
    labels: {
      en: "Snakebite",
      hi: "सर्पदंश",
      hinglish: "Saap kaatna",
    },
    prompts: {
      en: [
        "What first-response precautions are documented for snakebite prevention?",
        "What do approved materials say about avoiding snakebite risks?",
      ],
      hi: [
        "सर्पदंश से बचाव और प्रारंभिक सावधानियों के बारे में दस्तावेज़ क्या कहते हैं?",
        "साँप के काटने के जोखिम को कम करने के लिए क्या उपाय बताए गए हैं?",
      ],
      hinglish: [
        "Saap kaatne se bachav ke liye documents mein kya jankari hai?",
        "Snakebite prevention aur savdhani ke baare mein kya bataya gaya hai?",
      ],
    },
  },
  {
    id: "safety-guidelines",
    apiHazard: null,
    labels: {
      en: "Safety guidelines",
      hi: "सुरक्षा दिशानिर्देश",
      hinglish: "Suraksha niyam",
    },
    prompts: {
      en: [
        "What general household disaster preparedness steps are recommended?",
        "What items should be kept ready for seasonal hazards?",
      ],
      hi: [
        "सामान्य आपदा तैयारी के लिए परिवारों को क्या कदम उठाने चाहिए?",
        "मौसमी आपदाओं से पहले कौन-सी आवश्यक तैयारियाँ करनी चाहिए?",
      ],
      hinglish: [
        "Aapda taiyari ke liye parivar ko kaun se zaroori kadam uthane chahiye?",
        "Mausami aapdaon se pehle kya suraksha taiyari rakhni chahiye?",
      ],
    },
  },
  {
    id: "incident-info",
    apiHazard: null,
    labels: {
      en: "Incident info",
      hi: "घटना जानकारी",
      hinglish: "Ghatna jankari",
    },
    prompts: {
      en: [
        "What verified damage or incident statistics are published in approved reports?",
        "Which departmental disaster training modules are currently approved?",
      ],
      hi: [
        "स्वीकृत रिपोर्टों में कौन से सत्यापित क्षति या घटना विवरण उपलब्ध हैं?",
        "वर्तमान में कौन से विभागीय आपदा प्रशिक्षण मॉड्यूल स्वीकृत हैं?",
      ],
      hinglish: [
        "Manzoor reports mein kaun se verified ghatna ya nuksan ke aankde hain?",
        "Abhi kaun se departmental disaster training modules approved hain?",
      ],
    },
  },
];

export const DEFAULT_SUGGESTIONS: Record<LanguageCode, Array<{ text: string; hazard: ApiHazard | null }>> = {
  auto: [
    { text: "What do the approved flood preparedness documents say?", hazard: "flood" },
    { text: "लू से बचाव के लिए स्वीकृत दस्तावेज़ क्या कहते हैं?", hazard: "heat-wave" },
    { text: "Bijli girne par documents mein kya guidance hai?", hazard: "lightning" },
    { text: "What safety measures are advised during a cold wave?", hazard: "cold-wave" },
  ],
  en: [
    { text: "What do the approved flood preparedness documents say?", hazard: "flood" },
    { text: "What precautions are recommended during a heat wave?", hazard: "heat-wave" },
    { text: "What guidance is provided for lightning safety?", hazard: "lightning" },
    { text: "What safety measures are advised during a cold wave?", hazard: "cold-wave" },
  ],
  hi: [
    { text: "बाढ़ से बचाव के लिए स्वीकृत दस्तावेज़ क्या कहते हैं?", hazard: "flood" },
    { text: "लू से बचाव के लिए स्वीकृत दस्तावेज़ क्या कहते हैं?", hazard: "heat-wave" },
    { text: "वज्रपात से बचाव के लिए क्या दिशानिर्देश हैं?", hazard: "lightning" },
    { text: "शीतलहर से बचाव के लिए क्या उपाय बताए गए हैं?", hazard: "cold-wave" },
  ],
  hinglish: [
    { text: "Baadh se bachav ke liye manzoor documents kya kehte hain?", hazard: "flood" },
    { text: "Loo se bachav ke liye documents mein kya guidance hai?", hazard: "heat-wave" },
    { text: "Bijli girne par documents mein kya guidance hai?", hazard: "lightning" },
    { text: "Sheet lahar se bachav ke liye kya savdhaniyan rakhein?", hazard: "cold-wave" },
  ],
};

export function getCategoryById(id: CategoryId | null): CategoryDefinition | undefined {
  if (!id) return undefined;
  return DISASTER_CATEGORIES.find((cat) => cat.id === id);
}

export function getFollowUpSuggestions(
  lang: LanguageCode,
  activeHazard: ApiHazard | null,
  status: string
): Array<{ label: string; query: string; hazard: ApiHazard | null }> {
  const ui = resolveUiLanguage(lang);
  if (status !== "answered") {
    if (ui === "hi") {
      return [
        { label: "बाढ़ तैयारी मार्गदर्शन", query: "बाढ़ से बचाव के लिए स्वीकृत दस्तावेज़ क्या कहते हैं?", hazard: "flood" },
        { label: "लू से बचाव के उपाय", query: "लू से बचाव के लिए स्वीकृत दस्तावेज़ क्या कहते हैं?", hazard: "heat-wave" },
      ];
    }
    if (ui === "hinglish") {
      return [
        { label: "Baadh taiyari guidance", query: "Baadh se bachav ke liye manzoor documents kya kehte hain?", hazard: "flood" },
        { label: "Loo se bachav upay", query: "Loo se bachav ke liye documents mein kya guidance hai?", hazard: "heat-wave" },
      ];
    }
    return [
      { label: "Flood preparedness guidance", query: "What do the approved flood preparedness documents say?", hazard: "flood" },
      { label: "Heat wave safety precautions", query: "What precautions are recommended during a heat wave?", hazard: "heat-wave" },
    ];
  }

  if (ui === "hi") {
    return [
      { label: "सुरक्षा सावधानियाँ विस्तार से", query: "इस विषय में प्रमुख सुरक्षा सावधानियाँ क्या हैं?", hazard: activeHazard },
      { label: "अंग्रेज़ी में उत्तर दें", query: "Give the answer in English.", hazard: activeHazard },
    ];
  }
  if (ui === "hinglish") {
    return [
      { label: "Mukhya suraksha savdhaniyan", query: "Is vishay mein mukhya suraksha savdhaniyan kya hain?", hazard: activeHazard },
      { label: "Hindi mein batayein", query: "Give the answer in Hindi.", hazard: activeHazard },
    ];
  }
  const hazardText = activeHazard ? activeHazard.replace("-", " ") : "this topic";
  return [
    { label: "Key safety steps", query: `What are the key safety steps for ${hazardText}?`, hazard: activeHazard },
    { label: "Answer in Hindi", query: "Give the answer in Hindi.", hazard: activeHazard },
  ];
}
