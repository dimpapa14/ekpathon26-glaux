const storageKey = "noima-reading";
const visualDefaults = {
  size: "100",
  font: "sans",
  spacing: "1.55",
  letterSpacing: "auto",
  wordSpacing: "auto",
  paragraphSpacing: "normal",
  readingWidth: "default",
  theme: "default",
  contrast: false,
  visualCues: false,
  imageZoom: "100",
  imageLight: "normal",
  focusSection: false,
  boardTextShortcuts: false,
  reduceMotion: false,
  sentenceMode: false,
  sentenceHighlight: false,
};
const defaults = {
  ...visualDefaults,
  speechRate: "1",
  simpleReading: false,
  voiceControl: false,
  speakFocus: false,
  focusVoice: "",
};

export const readingProfiles = {
  albinism: {
    label: "Αλφισμός / Φωτοφοβία",
    settings: { size: "150", theme: "dark", contrast: true, imageLight: "dim", imageZoom: "150" },
  },
  "color-vision": {
    label: "Αχρωματοψία / δυσχρωματοψία",
    settings: { contrast: true, visualCues: true },
  },
  adhd: {
    label: "ΔΕΠΥ",
    settings: { reduceMotion: true, sentenceMode: true, readingWidth: "narrow" },
  },
  dyslexia: {
    label: "Δυσλεξία",
    settings: {
      size: "115", font: "spaced", spacing: "1.85", letterSpacing: "0.04em", wordSpacing: "0.08em",
      paragraphSpacing: "wide", readingWidth: "narrow", theme: "cream", sentenceMode: true,
    },
  },
  blindness: {
    label: "Ολική τύφλωση",
    settings: { boardTextShortcuts: true, reduceMotion: true, speakFocus: false },
  },
  "low-vision": {
    label: "Μειωμένη όραση",
    settings: { size: "175", spacing: "1.85", contrast: true, visualCues: true, imageZoom: "200" },
  },
};

export const readingPreferences = { ...defaults };
try {
  const saved = JSON.parse(localStorage.getItem(storageKey) || "{}");
  for (const key of Object.keys(defaults)) {
    if (typeof saved?.[key] === typeof defaults[key]) readingPreferences[key] = saved[key];
  }
  const previousAdhd = { ...visualDefaults, ...readingProfiles.adhd.settings, focusSection: true };
  if (saved && !saved.version && Object.entries(previousAdhd).every(([key, value]) => readingPreferences[key] === value)) {
    readingPreferences.focusSection = false;
    persistReadingPreferences();
  }
} catch {}

function applyReadingPreferences() {
  const html = document.documentElement;
  const { size, spacing, letterSpacing, wordSpacing, ...options } = readingPreferences;
  html.style.fontSize = size + "%";
  html.style.setProperty("--line-height", spacing);
  for (const [property, value] of [["letter-spacing", letterSpacing], ["word-spacing", wordSpacing]]) {
    if (value === "auto") html.style.removeProperty(`--reading-${property}`);
    else html.style.setProperty(`--reading-${property}`, value);
  }
  Object.assign(html.dataset, options);
}

export function setReadingPreference(key, value) {
  saveReadingPreferences({ [key]: value });
}

export function applyReadingProfile(profile) {
  if (Object.hasOwn(readingProfiles, profile)) {
    saveReadingPreferences({ ...visualDefaults, ...readingProfiles[profile].settings });
  }
}

export function matchingReadingProfile() {
  return Object.keys(readingProfiles).find((key) => {
    const values = { ...visualDefaults, ...readingProfiles[key].settings };
    return Object.entries(values).every(([field, value]) => readingPreferences[field] === value);
  }) || "";
}

export function resetReadingPreferences() {
  saveReadingPreferences(defaults);
}

function saveReadingPreferences(values) {
  Object.assign(readingPreferences, values);
  applyReadingPreferences();
  persistReadingPreferences();
  window.dispatchEvent(new Event("noima-preferences"));
}

function persistReadingPreferences() {
  try {
    localStorage.setItem(storageKey, JSON.stringify({ ...readingPreferences, version: 2 }));
  } catch {}
}

applyReadingPreferences();
