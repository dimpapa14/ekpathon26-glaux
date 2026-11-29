import {
  applyReadingProfile, matchingReadingProfile, readingPreferences, readingProfiles, resetReadingPreferences, setReadingPreference,
} from "./preferences.js";
import { greekFocusVoices } from "./voice-navigation.js";
import { icon, modal } from "./ui.js";

function select(key, id, label, options) {
  return `<div class="prefs-field"><label for="pref-${id}">${label}</label>
    <select id="pref-${id}" data-pref="${key}">${options
      .map(([value, text]) => `<option value="${value}">${text}</option>`).join("")}</select></div>`;
}

const groups = [
  ["Κείμενο και διάταξη", [
    select("size", "size", "Μέγεθος κειμένου", ["100", "115", "130", "150", "175", "200"].map((size) => [size, `${size}%`])),
    select("font", "font", "Γραμματοσειρά", [["sans", "Arial"], ["serif", "Georgia"], ["spaced", "Verdana (αραιή)"]]),
    select("spacing", "spacing", "Διάστιχο ανάγνωσης", [["1.55", "Κανονικό"], ["1.85", "Άνετο"], ["2.15", "Μεγάλο"]]),
    select("letterSpacing", "letter-spacing", "Απόσταση γραμμάτων", [["auto", "Αυτόματα"], ["0.04em", "Μικρή αύξηση"], ["0.08em", "Μέτρια αύξηση"], ["0.12em", "Μεγάλη αύξηση"]]),
    select("wordSpacing", "word-spacing", "Απόσταση λέξεων", [["auto", "Αυτόματα"], ["0.08em", "Μικρή αύξηση"], ["0.16em", "Μέτρια αύξηση"], ["0.24em", "Μεγάλη αύξηση"]]),
    select("paragraphSpacing", "paragraph-spacing", "Απόσταση παραγράφων", [["normal", "Κανονική"], ["wide", "Μεγάλη"]]),
    select("readingWidth", "reading-width", "Μήκος γραμμής", [["default", "Πλήρες"], ["narrow", "Σύντομο"], ["focused", "Πολύ σύντομο"]]),
  ]],
  ["Χρώμα και ορατότητα", [
    select("theme", "theme", "Φόντο εφαρμογής", [["default", "Φωτεινό"], ["cream", "Κρεμ"], ["dark", "Σκούρο"]]),
    '<label class="checkline"><input type="checkbox" data-pref="contrast"> Υψηλή αντίθεση</label>',
    '<label class="checkline"><input type="checkbox" data-pref="visualCues"> Έντονη σήμανση και υπογράμμιση συνδέσμων</label>',
  ]],
  ["Εικόνες και PDF", [
    '<label class="checkline"><input type="checkbox" data-pref="boardTextShortcuts"> Συντομεύσεις για τη μεταγραφή και την περιγραφή του πίνακα</label>',
    select("imageLight", "image-light", "Εμφάνιση εικόνας", [["normal", "Κανονική"], ["dim", "Πιο σκοτεινή"], ["invert", "Αντιστροφή"], ["mono", "Ασπρόμαυρη"], ["strong", "Πιο έντονη"]]),
    select("imageZoom", "image-zoom", "Μεγέθυνση προεπισκόπησης", ["100", "150", "200", "300", "400", "600"].map((zoom) => [zoom, zoom === "100" ? "Προσαρμογή" : `${zoom}%`])),
  ]],
  ["Συγκέντρωση", [
    '<label class="checkline"><input type="checkbox" data-pref="focusSection"> Μία ενότητα κειμένου κάθε φορά</label>',
    '<label class="checkline"><input type="checkbox" data-pref="reduceMotion"> Περιορισμός κίνησης</label>',
  ]],
  ["Ακρόαση", [
    '<label class="checkline"><input type="checkbox" data-pref="sentenceMode"> Ακρόαση ανά πρόταση</label>',
    '<label class="checkline"><input type="checkbox" data-pref="sentenceHighlight"> Επισήμανση πρότασης στην ακρόαση ανά πρόταση</label>',
    select("speechRate", "speech-rate", "Ταχύτητα εκφώνησης", [["0.75", "0,75×"], ["0.9", "0,9×"], ["1", "1×"], ["1.15", "1,15×"]]),
    `<div class="prefs-field" data-focus-help hidden>
        <label for="focus-voice">Ελληνική φωνή για το Tab</label>
        <select id="focus-voice"></select>
        <p data-focus-source></p>
        <button class="btn outline" type="button" data-test-focus>Δοκιμή εκφώνησης</button>
      </div>`,
  ]],
];

const shortcuts = [
  { key: "voiceControl", label: "Φωνητικός έλεγχος", icon: "mic" },
  { key: "speakFocus", label: "Εκφώνηση με Tab", icon: "volume" },
  { key: "simpleReading", label: "Με απλά λόγια", icon: "book" },
  { key: "contrast", label: "Υψηλή αντίθεση", icon: "contrast" },
  { key: "size", label: "Μεγαλύτερα γράμματα", icon: "expand", on: "150", off: "100" },
  { key: "spacing", label: "Άνετο διάστιχο", icon: "layers", on: "1.85", off: "1.55" },
  { key: "visualCues", label: "Έμφαση σε συνδέσμους", icon: "eye" },
  { key: "reduceMotion", label: "Περιορισμός κίνησης", icon: "pause" },
  { key: "sentenceMode", label: "Ακρόαση ανά πρόταση", icon: "headphones" },
];

function shortcutActive(item) {
  const value = readingPreferences[item.key];
  return item.on ? Number(value) > Number(item.off) : value;
}

export function openAccessibilityMenu() {
  modal("Προσβασιμότητα", `<div class="prefs">
    <fieldset class="prefs-group"><legend>Προφίλ προσβασιμότητας</legend>
      <div class="prefs-field fields">
        <label for="prefs-profile">Επιλογή προφίλ</label>
        <select id="prefs-profile" aria-describedby="prefs-profile-help">
          <option value="">Προσωπικές ρυθμίσεις</option>
          ${Object.entries(readingProfiles).map(([value, { label }]) => `<option value="${value}">${label}</option>`).join("")}
        </select>
      </div>
      <p class="prefs-profile-help" id="prefs-profile-help">Διάλεξε προφίλ και πάτησε «Εφαρμογή προφίλ». Μπορείς να αλλάξεις κάθε ρύθμιση αργότερα.</p>
      <div class="prefs-actions"><button class="btn outline" type="button" data-apply-profile disabled>Εφαρμογή προφίλ</button></div>
    </fieldset>
    <fieldset class="prefs-group basic-settings"><legend>Βασικές ρυθμίσεις</legend>
      <div class="quick-grid">${shortcuts.map(item => `<button type="button" class="quick-tile" data-shortcut="${item.key}" aria-pressed="false">
        ${icon(item.icon, 26)} <span>${item.label}</span><span class="quick-state" aria-hidden="true"></span></button>`).join("")}</div>
      <p data-voice-help hidden>Πάτησε «Φωνητική εντολή» ή Alt + Shift + K. Πες «επόμενο», «προηγούμενο», «ενεργοποίηση» ή «πάτησε» μαζί με το όνομα ενός κουμπιού. Σε λίστα, πες «επίλεξε» και το όνομα της επιλογής. Για κλείσιμο παραθύρου, πες «κλείσιμο». Μετά τη σύνδεση, η εφαρμογή στέλνει έως 5 δευτερόλεπτα ήχου στην OpenAI. Όταν η υπηρεσία δεν είναι διαθέσιμη, χρησιμοποιεί την αναγνώριση φωνής του browser όπου υποστηρίζεται. Με Escape ακυρώνεις.</p>
    </fieldset>
    <details class="advanced-settings"><summary>Προηγμένες ρυθμίσεις</summary>
    ${groups.map(([title, fields]) => `<fieldset class="prefs-group"><legend>${title}</legend>
      <div class="prefs-grid fields">${fields.join("")}</div></fieldset>`).join("")}
    <section class="prefs-preview" aria-labelledby="prefs-preview-title">
      <h3 id="prefs-preview-title">Προεπισκόπηση κειμένου</h3>
      <p>Στο απλό εκκρεμές, το νήμα κινείται γύρω από τη θέση ισορροπίας.</p>
      <p>Το μήκος του νήματος επηρεάζει την περίοδο της ταλάντωσης.</p>
    </section></details>
    <div class="prefs-actions">
      <button class="btn outline" type="button" data-reset-prefs>Επαναφορά προεπιλογών</button>
      <button class="btn primary" type="button" data-done>Ολοκλήρωση</button>
    </div>
    <p class="prefs-status" role="status"></p>
  </div>`, (dialog) => {
    const controls = dialog.querySelectorAll("[data-pref]");
    const status = dialog.querySelector(".prefs-status");
    const profile = dialog.querySelector("#prefs-profile");
    const applyProfile = dialog.querySelector("[data-apply-profile]");
    const voiceSelect = dialog.querySelector("#focus-voice");
    function refreshVoices() {
      const voices = greekFocusVoices().filter(voice => voice.voiceURI);
      voiceSelect.replaceChildren(new Option("Αυτόματη τοπική φωνή", ""));
      for (const voice of voices) {
        const source = voice.localService ? "στη συσκευή" : "μέσω διαδικτύου";
        voiceSelect.add(new Option(voice.name + " · " + source, voice.voiceURI));
      }
      voiceSelect.value = voices.some(voice => voice.voiceURI === readingPreferences.focusVoice)
        ? readingPreferences.focusVoice : "";
      const selected = voices.find(voice => voice.voiceURI === voiceSelect.value);
      dialog.querySelector("[data-focus-source]").textContent = selected && !selected.localService
        ? "Οι ετικέτες των στοιχείων αποστέλλονται στην υπηρεσία φωνής του browser."
        : voices.some(voice => voice.localService) ? "Με Tab ή Shift + Tab ακούς το στοιχείο που επιλέγεις."
        : "Για τοπική εκφώνηση χρησιμοποιείται η συνθετική φωνή eSpeak.";
    }
    voiceSelect.onchange = () => {
      setReadingPreference("focusVoice", voiceSelect.value);
      refreshVoices();
    };
    window.speechSynthesis?.addEventListener?.("voiceschanged", refreshVoices);
    dialog.addEventListener("close", () => {
      window.speechSynthesis?.removeEventListener?.("voiceschanged", refreshVoices);
    }, {once: true});
    const profileHelp = dialog.querySelector("#prefs-profile-help");
    const defaultHelp = profileHelp.textContent;
    function describeProfile() {
      profileHelp.textContent = profile.value === "blindness"
        ? "Προσθέτει συντομεύσεις για τη μεταγραφή και την περιγραφή του πίνακα. Η εκφώνηση με Tab της εφαρμογής απενεργοποιείται για να ακούς τον αναγνώστη οθόνης σου."
        : defaultHelp;
    }
    function syncControls() {
      refreshVoices();
      dialog.querySelector("[data-voice-help]").hidden = !readingPreferences.voiceControl;
      dialog.querySelector("[data-focus-help]").hidden = !readingPreferences.speakFocus;
      for (const item of shortcuts) {
        const tile = dialog.querySelector(`[data-shortcut="${item.key}"]`);
        const active = shortcutActive(item);
        tile.setAttribute("aria-pressed", String(active));
        tile.querySelector(".quick-state").textContent = active ? "✓ Ενεργό" : "Ανενεργό";
      }
      profile.value = matchingReadingProfile();
      describeProfile();
      applyProfile.disabled = true;
      for (const control of controls) {
        const value = readingPreferences[control.dataset.pref];
        if (control.type === "checkbox") control.checked = value;
        else control.value = value;
      }
    }
    syncControls();
    dialog.querySelector("[data-test-focus]").onclick = () => window.dispatchEvent(new Event("noima-test-focus"));
    for (const item of shortcuts) {
      dialog.querySelector(`[data-shortcut="${item.key}"]`).onclick = () => {
        const active = shortcutActive(item);
        setReadingPreference(item.key, item.on ? (active ? item.off : item.on) : !active);
        status.textContent = "";
        syncControls();
      };
    }
    for (const control of controls) {
      control.onchange = () => {
        status.textContent = "";
        setReadingPreference(control.dataset.pref, control.type === "checkbox" ? control.checked : control.value);
        syncControls();
      };
    }
    profile.onchange = () => {
      describeProfile();
      applyProfile.disabled = !profile.value;
      status.textContent = "";
    };
    applyProfile.onclick = () => {
      applyReadingProfile(profile.value);
      syncControls();
      profile.focus();
      status.textContent = `Εφαρμόστηκε το προφίλ «${readingProfiles[profile.value].label}».`;
    };
    dialog.querySelector("[data-reset-prefs]").onclick = () => {
      resetReadingPreferences();
      syncControls();
      profile.value = "";
      applyProfile.disabled = true;
      status.textContent = "Οι προεπιλογές επανήλθαν.";
    };
    dialog.querySelector("[data-done]").onclick = () => dialog.close();
  });
}
