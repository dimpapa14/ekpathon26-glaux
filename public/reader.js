import { microphoneUnavailable, mountLiveTranscription } from './live-transcription.js';
import { boardRegions, drawBoard, readingRegions, showBoardText, showExcerpt } from './board.js';
import { formulaReading, sentenceList } from './study-tools.js';
import { readingPreferences, setReadingPreference } from './preferences.js';
import { openUpload } from './upload.js';

const sections = [
  { key: 'transcription', title: 'Μεταγραφή', icon: 'file', empty: 'Η μεταγραφή θα εμφανιστεί εδώ μετά την ανάλυση.' },
  { key: 'diagram', title: 'Περιγραφή διαγράμματος', icon: 'grid', empty: 'Η περιγραφή διαγράμματος θα εμφανιστεί εδώ μετά την ανάλυση.' },
  { key: 'explanation', title: 'Επεξήγηση', icon: 'book', empty: 'Η επεξήγηση θα εμφανιστεί εδώ μετά την ανάλυση.' },
  { key: 'personal', title: 'Προσωπικές σημειώσεις', icon: 'edit' },
];

const diagramSpeech = {
  key: 'diagram-explanation',
  title: 'Σχήμα και εξίσωση',
  sectionKeys: ['diagram', 'explanation'],
};

const fullCrop = [0, 0, 100, 100];
const cropLabels = ['Αριστερά', 'Πάνω', 'Δεξιά', 'Κάτω'];
const dateFormatter = new Intl.DateTimeFormat('el-GR', { dateStyle: 'long', timeZone: 'UTC' });
function speechChunks(item) {
  return item.text.match(/[\s\S]{1,349}(?:\s|$)|[\s\S]{1,350}/gu)
    .filter(text => text.trim()).map(text => ({...item, text}));
}

function displayDate(value) {
  if (!value) return '';
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : dateFormatter.format(parsed);
}

function contentOf(note) {
  return Object.fromEntries(sections.map(({ key }) => [key, note[key] ?? '']));
}

export async function mountReader(main, noteId, ctx) {
  const { api, esc, icon } = ctx;
  const endpoint = `/api/notes/${encodeURIComponent(noteId)}`;
  const backLink = `<a class="reader-back" href="#library">${icon('chevron-left', 18)} Βιβλιοθήκη</a>`;
  const root = document.createElement('div');
  root.className = 'note-reader';
  root.innerHTML = `${backLink}<p class="reader-loading" role="status">${icon('loader', 20)} Φόρτωση σημείωσης…</p>`;
  main.replaceChildren(root);

  let note;
  try {
    note = await api(endpoint);
  } catch (error) {
    root.innerHTML = `${backLink}<h1>Η σημείωση δεν άνοιξε</h1><p role="alert">${esc(error.message || 'Δοκιμάστε ξανά από τη βιβλιοθήκη.')}</p>`;
    return () => root.remove();
  }

  let draft = contentOf(note);
  let study = JSON.parse(note.study_data || '{}');
  let sentenceIndex = 0;
  let mode = readingPreferences.sentenceMode;
  let editing = false;
  let simpleRequest = null;
  let chatHistory = [];
  let chatRequest = null;
  let lastSimplePreference = readingPreferences.simpleReading;
  let deleted = false;
  let pending = '';
  let analysisFailed = false;
  let active = true;
  let page = Math.min(Math.max(1, note.page || 1), Math.max(1, note.pages || 1));
  let crop = [...fullCrop];
  let cropOpen = false;
  let straightened = Boolean(note.straightened);
  let previewReady = false;
  let previewAttempt = 0;
  let drag = null;
  let selectedSpeech = 'all';
  let personalLanguage = 'el';
  const canSpeak = ctx.session?.greekSpeech && typeof Audio === "function";
  const recordingType = ['audio/webm', 'audio/mp4', 'audio/ogg'].find(type => window.MediaRecorder?.isTypeSupported(type));
  const dictationUnavailable = microphoneUnavailable(ctx.session?.greekSpeech) ||
    (!recordingType ? 'Ο browser δεν υποστηρίζει συμβατή εγγραφή ήχου για υπαγόρευση.' : '');
  const canDictate = !dictationUnavailable;
  const audioCache = new Map();
  let recognizer = null;
  let speechState = 'idle';
  let playback = null;
  let speechRate = Number(readingPreferences.speechRate ?? 1);
  const course = ctx.library?.courses?.find((item) => String(item.id) === String(note.course_id));
  const courseTitle = course?.name || course?.title;
  const context = [courseTitle, note.unit, displayDate(note.date)].filter(Boolean);
  const pageSummary = note.kind === 'pdf' && note.pages > 1;
  const originalType = note.kind === 'pdf' ? 'αρχικού PDF' : 'αρχικής εικόνας';
  const originalLabel = `Προβολή ${originalType}`;
  const sourceFirst = !note.sample && !note.transcription && !note.diagram && !note.explanation;
  const isDirty = () => Object.keys(changedFields()).length > 0;
  const hasCrop = () => crop.some((value, index) => value !== fullCrop[index]);

  root.innerHTML = `
    ${backLink}
    <header class="reader-heading">
      <div>
        ${context.length ? `<p class="reader-context">${context.map(esc).join(' <span aria-hidden="true">·</span> ')}</p>` : ''}
        <h1>${esc(note.title || 'Σημείωση')}</h1>
        <p class="reader-sample" ${note.sample ? '' : 'hidden'}>${icon('file', 16)} Δείγμα με έτοιμη ανάλυση</p>
      </div>
      <div class="reader-actions reader-edit-actions">
        <button class="reader-button" type="button" data-action="edit">${icon('edit', 18)} <span>Επεξεργασία</span></button>
        <button class="reader-button" type="button" data-action="delete-note" hidden>Διαγραφή σημείωσης</button>
        <button class="reader-button reader-primary" type="button" data-action="save" aria-disabled="true">${icon('save', 18)} Αποθήκευση</button>
      </div>
    </header>
    <p class="reader-feedback" data-feedback="save" role="status"></p>
    <p role="status" id="pdf-material-status" ${pageSummary ? '' : 'hidden'}></p>
    <button type="button" id="chat-launcher" popovertarget="lesson-chat" aria-haspopup="dialog">
      ${icon('chat', 22)} <span>Ρώτησε για το μάθημα</span>
    </button>
    <section popover="auto" id="lesson-chat" class="reader-card" role="dialog" aria-labelledby="chat-title">
      <div class="chat-layout">
      <header class="dialog-bar"><h2 id="chat-title">Ρώτησε για το μάθημα</h2>
        <button class="reader-button" type="button" popovertarget="lesson-chat" popovertargetaction="hide" aria-label="Κλείσιμο συνομιλίας">${icon('x', 18)}</button>
      </header>
          <div class="chat-history" tabindex="0" role="region" aria-label="Ιστορικό συνομιλίας">
          <p id="chat-help"></p>
          <div id="chat-log" role="log" aria-label="Συνομιλία για το μάθημα" aria-relevant="additions"></div>
          </div>
          <form id="chat-form">
            <label for="chat-question">Η ερώτησή σου</label>
            <textarea id="chat-question" maxlength="2000" rows="2" required aria-describedby="chat-help"></textarea>
            <button class="reader-button" type="submit">Αποστολή ερώτησης</button>
          </form>
          <p class="reader-feedback" data-feedback="chat" role="status"></p>
      </div>
    </section>
    <nav class="reader-jumps" aria-label="Μετάβαση στη σημείωση">
      <button type="button" data-jump="reader-title-transcription" hidden>Μεταγραφή πίνακα</button>
      <button type="button" data-jump="reader-title-diagram" hidden>Περιγραφή διαγράμματος</button>
      <button type="button" data-jump="reader-title-explanation" hidden>Εξήγηση με απλά λόγια</button>
      <button type="button" data-jump="reader-source-title">Αρχικό υλικό</button>
      <button type="button" data-jump="reader-listen-title">Ακρόαση</button>
      <button type="button" data-jump="live-panel">Ζωντανή μεταγραφή</button>
      <button type="button" data-jump="ai-quiz">Κουίζ</button>
    </nav>
    <div class="reader-layout">
      <div class="reader-main">
        <label id="focus-section-controls" hidden>Ενότητα για συγκέντρωση
          <select id="focus-section">${sections.map(({key, title}) => `<option value="${key}">${title}</option>`).join('')}</select>
        </label>
        ${sections.map(({ key, title, icon: iconName }) => `
          <section class="reader-card reader-section" data-reading-section="${key}" aria-labelledby="reader-title-${key}">
            <div class="reader-section-heading">
              <span class="reader-section-icon">${icon(iconName, 20)}</span>
              <h2 id="reader-title-${key}" tabindex="-1">${title}<span data-transcription-page ${key === 'transcription' && pageSummary ? '' : 'hidden'}></span></h2>
            </div>
            ${key === 'explanation' ? `<div data-simple-controls>
              <p data-simple-status class="reader-feedback" role="status"></p>
              <button class="reader-button" type="button" data-action="retry-simple" hidden>Δοκίμασε ξανά</button>
              <div id="simple-reading" hidden></div>
            </div>` : ''}
            ${key === 'personal' ? `
              <textarea id="reader-field-${key}" data-field="${key}" aria-labelledby="reader-title-${key}" lang="el" rows="4" placeholder="Προσθέστε τις δικές σας σημειώσεις…"></textarea>
              <div class="reader-actions reader-personal-actions">
                <label class="reader-language-selection" for="reader-dictation-language">Γλώσσα υπαγόρευσης και ανάγνωσης
                  <select id="reader-dictation-language">
                    <option value="el">Ελληνικά</option>
                    <option value="en">Αγγλικά</option>
                  </select>
                </label>
                <button class="reader-button" type="button" data-action="dictate" aria-describedby="reader-dictate-status">${icon('mic', 18)} <span>Υπαγόρευση</span></button>
                <button class="reader-button" type="button" data-action="save" aria-disabled="true">${icon('save', 18)} Αποθήκευση</button>
              </div>
              <p class="reader-feedback" id="reader-dictate-status" data-feedback="dictate" role="status">Η ηχογράφηση αποστέλλεται στην OpenAI μετά τη διακοπή.</p>
            ` : `<div class="reader-section-content" data-content="${key}"></div>`}
            ${key === 'diagram' ? `
              <button class="reader-button reader-diagram-action" type="button" data-action="listen-diagram" aria-controls="reader-speech-section" hidden>${icon('headphones', 18)} Ακρόαση σχήματος και εξίσωσης</button>
            ` : ''}
          </section>
        `).join('')}
        <section class="reader-card reader-listen" aria-labelledby="reader-listen-title">
          <div class="reader-listen-heading">
            <span class="reader-section-icon">${icon('headphones', 23)}</span>
            <h2 id="reader-listen-title" tabindex="-1">Ακρόαση σημείωσης<span id="speech-page"></span></h2>
          </div>
          ${note.sample && ['pendulum.jpg', 'derivative.jpg'].includes(note.filename) ? `
            <details ${canSpeak ? '' : 'open'}><summary>Αποθηκευμένη εκφώνηση της αρχικής εξήγησης</summary>
            <audio controls preload="none" aria-label="Ακρόαση έτοιμης εξήγησης" src="/assets/sample-audio/${note.filename.split('.')[0]}.wav"></audio></details>` : ''}
          <div class="reader-listen-controls" ${!canSpeak && note.sample ? 'hidden' : ''}>
            <label class="reader-speech-selection" for="reader-speech-section">Ενότητα
              <select id="reader-speech-section" aria-describedby="reader-voice-status">
                <option value="all">Όλες οι ενότητες</option>
                <option value="${diagramSpeech.key}">${diagramSpeech.title}</option>
                ${sections.map(({ key, title }) => `<option value="${key}">${title}</option>`).join('')}
              </select>
            </label>
            <div class="reader-actions">
              <button class="reader-button reader-play" type="button" data-action="play" aria-describedby="reader-voice-status">${icon('play', 19)} <span>Αναπαραγωγή</span></button>
              <button class="reader-button" type="button" data-action="stop" aria-label="Διακοπή ακρόασης" title="Διακοπή ακρόασης" disabled>${icon('stop', 18)}</button>
            </div>
          </div>
          <label><input type="checkbox" id="sentence-mode"> Ακρόαση ανά πρόταση</label>
          <div id="sentence-panel" hidden>
            <p id="sentence-position" role="status"></p><p id="sentence-text" class="reader-reading-text"></p>
            <div class="reader-actions"><button class="reader-button" data-action="prev-sentence">Προηγούμενη πρόταση</button>
            <button class="reader-button" data-action="repeat">Ξανά</button><button class="reader-button" data-action="next-sentence">Επόμενη πρόταση</button></div>
            <label><input type="checkbox" id="sentence-highlight"> Επισήμανση πρότασης</label>
          </div>
          <p class="reader-feedback" id="reader-voice-status" data-feedback="voices" role="status"></p>
          <p class="reader-feedback" data-feedback="speech" role="status"></p>
        </section>
        <details class="reader-card" id="ai-quiz"><summary>Κουίζ AI · 3 ερωτήσεις</summary>
          <p id="quiz-help"></p>
          <button class="reader-button" data-action="quiz">Δημιουργία κουίζ</button>
          <div id="quiz-questions"></div>
          <button class="reader-button" data-action="grade">Αξιολόγηση απαντήσεων</button>
          <p class="reader-feedback" data-feedback="quiz" role="status"></p>
        </details>
      </div>
      <div class="reader-source-column">
        <aside class="reader-card reader-source" aria-labelledby="reader-source-title">
          <div class="reader-section-heading">
            <span class="reader-section-icon">${icon(note.kind === 'pdf' ? 'file' : 'image', 20)}</span>
            <h2 id="reader-source-title" tabindex="-1">Αρχικό υλικό</h2>
          </div>
          ${pageSummary ? `
            <div class="reader-page-controls">
              <button class="reader-button" type="button" data-action="previous" aria-label="Προηγούμενη σελίδα" title="Προηγούμενη σελίδα">${icon('chevron-left', 20)}</button>
              <label for="reader-page" class="reader-page-label">Σελίδα <input id="reader-page" type="number" min="1" max="${note.pages}" value="${page}" inputmode="numeric"> <span>από ${note.pages}</span></label>
              <button class="reader-button" type="button" data-action="next" aria-label="Επόμενη σελίδα" title="Επόμενη σελίδα">${icon('chevron-right', 20)}</button>
            </div>` : ''}
          ${note.kind === 'image' && !note.sample ? `
            <div class="reader-actions reader-source-actions">
              <button class="reader-button" type="button" data-action="add-image">${icon('plus', 18)} Προσθήκη εικόνας</button>
              <button class="reader-button" type="button" data-action="previous-image" aria-label="Προηγούμενη εικόνα" title="Προηγούμενη εικόνα" hidden>${icon('chevron-left', 20)}</button>
              <select id="reader-image-page" aria-label="Επιλογή εικόνας" hidden></select>
              <button class="reader-button" type="button" data-action="next-image" aria-label="Επόμενη εικόνα" title="Επόμενη εικόνα" hidden>${icon('chevron-right', 20)}</button>
              <span data-image-position role="status"></span>
            </div>` : ''}
          <div>
            <div class="reader-preview" aria-busy="true">
              <div class="reader-preview-image"></div><div id="board-text-overlay" class="board-layer" hidden></div>
              <div class="reader-crop-box" hidden></div>
            </div>
            <button class="reader-button" type="button" id="board-toggle" aria-controls="board-text-overlay" aria-pressed="false" hidden>Κείμενο πάνω στον πίνακα</button>
            <button class="reader-button" type="button" data-action="review-crop" aria-controls="reader-crop-controls" hidden>Επιλογή περιοχής στην εικόνα</button>
            <p class="board-selection" role="status"></p>
            <p class="reader-feedback" data-feedback="preview" role="status"></p>
          </div>
          <div class="reader-actions reader-source-actions">
            <button class="reader-button" type="button" data-action="retry-preview" hidden>${icon('refresh', 18)} Νέα φόρτωση</button>
            <button class="reader-button reader-primary" type="button" data-action="read-board" aria-haspopup="dialog" disabled>${icon('book', 18)} Ανάγνωση πίνακα</button>
            <button class="reader-button" type="button" data-action="expand" disabled>${icon('expand', 18)} Μεγέθυνση</button>
            <button class="reader-button" type="button" data-action="describe" hidden>${icon('grid', 18)} Μετάβαση στην περιγραφή διαγράμματος</button>
          </div>
          <details class="source-tools" ${sourceFirst ? 'open' : ''}>
            <summary>${note.sample ? 'Αρχείο σημείωσης' : 'Αρχείο, περικοπή και ανάλυση'}</summary>
          ${note.filename ? `<p class="reader-filename">${esc(note.filename)}</p>` : ''}
            ${note.kind === 'image' && !note.sample ? `
              <label for="reader-material-type">Τύπος υλικού</label>
              <select id="reader-material-type"><option value="unknown">Εικόνα</option><option value="board">Πίνακας</option><option value="notes">Σημειώσεις</option></select>` : ''}
            <div class="reader-actions reader-source-actions">
            <a class="reader-button" data-original="view" href="${endpoint}/original?view=1" aria-label="${originalLabel} σε νέα καρτέλα" target="_blank" rel="noopener">${icon('eye', 18)} ${originalLabel}</a>
            <a class="reader-button" data-original="download" href="${endpoint}/original" download>${icon('file', 18)} Λήψη ${originalType}</a>
            </div>
            <label ${note.canStraighten ? '' : 'hidden'}><input type="checkbox" id="straighten-board" ${straightened ? 'checked' : ''}> Περικοπή και ευθυγράμμιση εικόνας</label>
            <button type="button" class="reader-button" data-action="find-board" hidden>Εντοπισμός ορίων και νέα ανάλυση</button>
          <div class="reader-actions reader-source-actions">
            <button class="reader-button" type="button" data-action="crop" aria-controls="reader-crop-controls" aria-expanded="false" ${note.sample ? 'hidden' : ''} disabled>${icon('crop', 18)} <span>Επιλογή περιοχής</span></button>

          </div>
          <div id="reader-crop-controls" class="reader-crop-controls" hidden>
            <p id="reader-crop-help">Σύρετε πάνω στην εικόνα ή ορίστε τα όρια της περιοχής ως ποσοστά.</p>
            <div class="reader-crop-inputs">
              ${cropLabels.map((label, index) => `<label>${label} (%)<input type="number" min="0" max="100" step="1" inputmode="numeric" data-crop-index="${index}" aria-describedby="reader-crop-help"></label>`).join('')}
            </div>
            <button class="reader-button" type="button" data-action="reset-crop">${icon('refresh', 16)} Επαναφορά περιοχής</button>
            <p class="reader-feedback" data-feedback="crop" role="status"></p>
          </div>
          <div class="reader-analysis" ${note.sample ? 'hidden' : ''}>
            <p class="reader-result-page"></p>
            <p class="reader-analysis-target"></p>
            <button class="reader-button reader-primary" type="button" data-action="analyze"></button>
            ${ctx.session?.aiProvider ? `<p class="reader-feedback">Η επιλεγμένη εικόνα αποστέλλεται στην υπηρεσία ${esc(ctx.session.aiProvider)} για ανάλυση.</p>` : ''}
            ${ctx.session?.configured === false ? '<p class="reader-feedback">Για ανάλυση νέου υλικού χρειάζεται κλειδί Gemini ή OpenAI. Μπορείς να δοκιμάσεις τα έτοιμα δείγματα στη <a href="#library">βιβλιοθήκη</a>.</p>' : ''}
          </div>
          </details>
          <p class="reader-feedback" data-feedback="analysis" role="status"></p>
        </aside>
        <details class="reader-card" id="live-panel" open>
          <summary>Ζωντανή μεταγραφή</summary>
          <p>Με την έναρξη, ο ήχος του μικροφώνου μεταδίδεται στην OpenAI. Μετά τη διακοπή μπορείς να αποθηκεύσεις ολόκληρη τη μεταγραφή.</p>
          <button class="reader-button" type="button" id="live-toggle">Έναρξη μεταγραφής</button>
          <p id="live-status" role="status"></p>
          <div id="live-text" tabindex="0" role="region" aria-label="Κείμενο ζωντανής μεταγραφής" hidden></div>
          <button class="reader-button" type="button" id="live-save" hidden>Αποθήκευση μεταγραφής στη σημείωση</button>
          <p id="live-save-status" role="status"></p>
          <details id="live-saved"><summary>Αποθηκευμένες ζωντανές μεταγραφές</summary><div></div></details>
          <span class="sr-only" id="live-final" role="status"></span>
        </details>
      </div>
    </div>
    <dialog class="reader-dialog" aria-labelledby="reader-dialog-title">
      <header><h2 id="reader-dialog-title">Προεπισκόπηση αρχικού υλικού</h2>
        <form method="dialog"><button class="reader-button" aria-label="Κλείσιμο προεπισκόπησης" title="Κλείσιμο προεπισκόπησης" autofocus>${icon('x', 20)}</button></form>
      </header>
      <div class="reader-dialog-tools"><label class="reader-dialog-zoom" for="reader-preview-zoom">Μεγέθυνση εικόνας
        <select id="reader-preview-zoom">
          <option value="100">Προσαρμογή</option>
          <option value="150">150%</option>
          <option value="200">200%</option>
          <option value="300">300%</option>
          <option value="400">400%</option>
          <option value="600">600%</option>
        </select>
      </label>
      <label class="reader-dialog-zoom" for="reader-preview-light">Εμφάνιση εικόνας
        <select id="reader-preview-light">
          <option value="normal">Κανονική</option><option value="dim">Πιο σκοτεινή</option>
          <option value="invert">Αντιστροφή</option><option value="mono">Ασπρόμαυρη</option>
          <option value="strong">Ενισχυμένη αντίθεση</option>
        </select>
      </label><button class="reader-button" type="button" id="expanded-overlay" aria-controls="expanded-board-layer" aria-pressed="false" hidden>Κείμενο πάνω στον πίνακα</button></div>
      <div class="board-scene">
        <div class="reader-dialog-content" tabindex="0" role="region" aria-label="Μεγεθυμένη εικόνα αρχικού υλικού"></div>
        <section class="board-card" aria-label="Αναγνωρισμένο κείμενο" tabindex="0" hidden>
          <div aria-live="polite" aria-atomic="true">
            <p class="board-position"></p>
            <div class="board-text"></div>
          </div>
          <div class="board-card-controls">
            <button class="reader-button" type="button" data-board="prev">Προηγούμενο</button>
            <button class="reader-button" type="button" data-board="next">Επόμενο</button>
            <button class="reader-button" type="button" data-board="smaller" aria-label="Μείωση μεγέθους κειμένου">A−</button>
            <button class="reader-button" type="button" data-board="larger" aria-label="Αύξηση μεγέθους κειμένου">A+</button>
          </div>
          <button class="reader-button" type="button" data-board="speak">Ακρόαση αποσπάσματος</button>
          <p data-board="speech-status" role="status"></p>
          <button class="reader-button" type="button" data-board="excerpt" aria-expanded="false" aria-controls="board-excerpt">Μεγέθυνση αποσπάσματος</button>
          <div class="board-excerpt" id="board-excerpt" hidden></div>
        </section>
      </div>
    </dialog>
  `;

  const query = (selector) => root.querySelector(selector);
  const action = (name) => query(`[data-action="${name}"]`);
  const materialLabels = () => note.kind === 'pdf' || note.material_type === 'notes'
    ? ['Ανάγνωση σημειώσεων', 'Κείμενο πάνω στις σημειώσεις', 'Μεταγραφή σημειώσεων', 'Απόσπασμα σημειώσεων']
    : note.material_type === 'unknown'
      ? ['Ανάγνωση υλικού', 'Κείμενο πάνω στην εικόνα', 'Μεταγραφή υλικού', 'Απόσπασμα υλικού']
      : ['Ανάγνωση πίνακα', 'Κείμενο πάνω στον πίνακα', 'Μεταγραφή πίνακα', 'Απόσπασμα πίνακα'];
  const field = (key) => query(`[data-field="${key}"]`);
  const chatPanel = query('#lesson-chat');
  const chatLauncher = query('#chat-launcher');
  chatPanel.addEventListener('toggle', event => {
    if (event.newState === 'open') (query('#chat-form').hidden ? chatPanel.querySelector('button') : query('#chat-question')).focus();
    else if (document.activeElement === document.body) chatLauncher.focus();
  });
  const preview = query('.reader-preview');
  const previewImage = query('.reader-preview-image');
  const cropBox = query('.reader-crop-box');
  const dialog = query('.reader-dialog');
  const dialogContent = query('.reader-dialog-content');
  const previewZoom = query('#reader-preview-zoom');
  const previewLight = query('#reader-preview-light');
  const boardCard = query('.board-card');
  const boardControl = name => boardCard.querySelector(`[data-board="${name}"]`);
  const boardTextSizes = [1.1, 1.4, 1.8, 2.25, 2.8, 3.4];
  let boardSize = 2;
  let boardIndex = 0;
  let boardPage = [];
  let boardImage = null;
  const speechSection = query('#reader-speech-section');
  const dictationLanguage = query('#reader-dictation-language');
  const stopLive = mountLiveTranscription(query('#live-panel'), api, ctx.session?.greekSpeech, endpoint);
  function setReadingOrder(needsAnalysis) {
    const layout = query('.reader-layout');
    const first = query(needsAnalysis ? '.reader-source-column' : '.reader-main');
    if (layout.firstElementChild !== first) layout.prepend(first);
    layout.classList.toggle('reader-source-first', needsAnalysis);
    const panel = query('.reader-analysis');
    if (needsAnalysis) preview.parentElement.before(panel);
    else query('.source-tools').append(panel);
  }
  setReadingOrder(sourceFirst);
  const setFeedback = (channel, message, error = false) => {
    const element = query(`[data-feedback="${channel}"]`);
    if (element.textContent !== message) element.textContent = message;
    if (channel === 'speech' && dialog.open && !boardCard.hidden) boardControl('speech-status').textContent = message;
    element.classList.toggle('reader-error', error);
  };

  query('#chat-form').onsubmit = async event => {
    event.preventDefault();
    const input = query('#chat-question');
    const question = input.value.trim();
    if (!question || chatRequest || pending || materialChanged() || !ctx.session?.configured) return;
    const request = new AbortController();
    chatRequest = request;
    updateControls();
    setFeedback('chat', 'Ετοιμάζεται η απάντηση…');
    try {
      const result = await api(endpoint + '/chat', {method:'POST', signal:request.signal, body:{
        version:note.version, question, history:chatHistory, simple:readingPreferences.simpleReading,
      }});
      if (!active || chatRequest !== request) return;
      const { renderChatTurn } = await import('./chat-format.js');
      if (!active || chatRequest !== request) return;
      const log = query('#chat-log');
      log.append(renderChatTurn(question, result.answer));
      log.lastElementChild.scrollIntoView({block: 'start', inline: 'nearest'});
      chatHistory = [...chatHistory, {question, answer:result.answer}].slice(-6);
      input.value = '';
      setFeedback('chat', '');
    } catch (error) {
      if (active && chatRequest === request) setFeedback('chat', error.message, true);
    } finally {
      if (chatRequest === request) chatRequest = null;
      if (active) updateControls();
    }
  };

  function renderQuiz() {
    const questions = note.quiz?.questions || [];
    const list = query('#quiz-questions');
    list.replaceChildren();
    questions.forEach((question, index) => {
      const label = document.createElement('label');
      label.htmlFor = `quiz-answer-${index}`;
      label.textContent = `${index + 1}. ${question}`;
      const answer = document.createElement('textarea');
      answer.id = label.htmlFor;
      answer.dataset.quizIndex = index;
      answer.maxLength = 4000;
      answer.value = study.quizAnswers?.[question] || '';
      const feedback = document.createElement('p');
      feedback.dataset.quizFeedback = index;
      const result = note.quiz.evaluations?.[index];
      if (result) feedback.textContent = `${result.verdict} · ${result.feedback}`;
      list.append(label, answer, feedback);
    });
    action('quiz').hidden = Boolean(questions.length);
    action('grade').hidden = !questions.length;
    query('#quiz-help').textContent = questions.length
      ? ctx.session?.configured
        ? `Απάντησε και στις τρεις ερωτήσεις. Με την αξιολόγηση οι απαντήσεις σου αποστέλλονται στην υπηρεσία ${ctx.session.aiProvider}.`
        : 'Μπορείς να απαντήσεις και να αποθηκεύσεις τις απαντήσεις σου. Η αυτόματη αξιολόγηση χρειάζεται κλειδί Gemini ή OpenAI.'
      : !ctx.session?.configured ? 'Η δημιουργία κουίζ χρειάζεται κλειδί Gemini ή OpenAI στον διακομιστή.'
      : `Η υπηρεσία ${ctx.session.aiProvider} δημιουργεί ερωτήσεις από την αποθηκευμένη ανάλυση της σημείωσης.`;
  }

  async function runQuiz(operation) {
    if (pending) return;
    if (isDirty()) {
      await save();
      if (!active || isDirty()) {
        if (active) setFeedback('quiz', 'Δεν αποθηκεύτηκαν οι αλλαγές. Έλεγξε το μήνυμα αποθήκευσης.', true);
        return;
      }
    }
    stopDictation();
    pending = operation;
    let focusFirstAnswer = false;
    const activity = operation === 'grade' ? 'Αξιολόγηση απαντήσεων…' : 'Δημιουργία ερωτήσεων…';
    setFeedback('quiz', activity);
    updateControls();
    try {
      const updated = await api(`${endpoint}/${operation}`, {method: 'POST', body: {version: note.version}});
      if (!active) return;
      focusFirstAnswer = operation === 'quiz' && document.activeElement === action('quiz');
      replaceNote(updated);
      setFeedback('quiz', operation === 'quiz' ? 'Το κουίζ είναι έτοιμο.' : 'Η αξιολόγηση αποθηκεύτηκε.');
    } catch (error) {
      if (active) setFeedback('quiz', error.message, true);
    } finally {
      pending = '';
      if (active) {
        updateControls();
        if (focusFirstAnswer) query('#quiz-answer-0')?.focus();
      }
    }
  }

  function materialChanged() {
    return ['transcription', 'diagram', 'explanation'].some(key => draft[key] !== note[key]);
  }

  function simpleVisible() {
    return readingPreferences.simpleReading && !editing && !materialChanged() && Boolean(note.simple_text);
  }

  function syncSimpleReading() {
    const enabled = readingPreferences.simpleReading;
    const hasMaterial = ['transcription','diagram','explanation'].some(key => draft[key].trim());
    query('[data-jump="reader-title-explanation"]').hidden = !enabled || editing || !hasMaterial;
    const panel = query('#simple-reading');
    const status = query('[data-simple-status]');
    query('[data-simple-controls]').hidden = editing || !enabled;
    panel.hidden = !simpleVisible();
    query('[data-content="explanation"]').hidden = !panel.hidden;
    action('retry-simple').hidden = true;
    if (!panel.hidden) {
      panel.replaceChildren(...note.simple_text.split('\n').filter(Boolean).map(line => {
        const p = document.createElement('p');
        p.className = 'reader-reading-text';
        p.textContent = line;
        return p;
      }));
      status.textContent = 'Η εξήγηση με απλά λόγια.';
      return;
    }
    status.textContent = '';
    if (!enabled || editing || !hasMaterial) return;
    if (materialChanged()) {
      status.textContent = 'Αποθήκευσε τις αλλαγές για να δεις τη νέα εξήγηση.';
      return;
    }
    if (!note.sample && !ctx.session?.configured) {
      status.textContent = 'Η απλή εξήγηση χρειάζεται σύνδεση με την υπηρεσία AI.';
      return;
    }
    const version = note.version;
    status.textContent = 'Ετοιμάζεται η εξήγηση με απλά λόγια.';
    if (simpleRequest === version) return;
    simpleRequest = version;
    api(endpoint + '/simple', {method:'POST', body:{version}}).then(result => {
      if (!active || note.version !== version) return;
      note.simple_text = result.text;
      if (readingPreferences.simpleReading && !editing && playback) stopSpeech();
      syncSimpleReading();
      updateControls();
    }).catch(error => {
      if (!active || note.version !== version || !readingPreferences.simpleReading || editing) return;
      status.textContent = 'Δεν ετοιμάστηκε η απλή εξήγηση. ' + error.message;
      action('retry-simple').hidden = false;
    }).finally(() => {
      if (simpleRequest === version) simpleRequest = null;
    });
  }

  function renderContent() {
    renderQuiz();
    for (const { key, empty } of sections) {
      if (key === 'personal') {
        field(key).value = draft[key];
        continue;
      }
      const container = query(`[data-content="${key}"]`);
      if (editing) {
        const textarea = document.createElement('textarea');
        textarea.id = `reader-field-${key}`;
        textarea.dataset.field = key;
        textarea.value = draft[key];
        textarea.rows = 6;
        textarea.setAttribute('aria-labelledby', `reader-title-${key}`);
        if (key === 'transcription') textarea.lang = note.language === 'en' ? 'en' : 'el';
        container.replaceChildren(textarea);
      } else if (draft[key].trim()) {
        const content = document.createDocumentFragment();
        // Keep the original separators in the text while CSS controls the visible paragraph gap.
        const parts = draft[key].split(/((?:\r?\n|\r(?!\n))(?:[^\S\r\n]*(?:\r?\n|\r(?!\n)))+)/u);
        for (const part of parts) {
          if (!part.trim()) {
            content.append(part);
            continue;
          }
          const paragraph = document.createElement('p');
          paragraph.className = 'reader-reading-text';
          if (key === 'transcription') paragraph.lang = note.language === 'en' ? 'en' : 'el';
          paragraph.textContent = part;
          content.append(paragraph);
        }
        container.replaceChildren(content);
      } else {
        const placeholder = document.createElement('p');
        placeholder.className = 'reader-empty';
        placeholder.textContent = empty;
        container.replaceChildren(placeholder);
      }
    }
    syncSimpleReading();
  }

  function synthesisQueue() {
    const languages = { transcription: note.language === 'en' ? 'en' : 'el', personal: personalLanguage };
    const selectedKeys = selectedSpeech === diagramSpeech.key ? diagramSpeech.sectionKeys : [selectedSpeech];
    return sections
      .filter(({ key }) => (selectedSpeech === 'all' || selectedKeys.includes(key)) && (key === 'explanation' && simpleVisible() || draft[key].trim()))
      .map(({ key, title }) => {
        const language = languages[key] || 'el';
        return {
          title,
          language,
          text: key === 'explanation' && simpleVisible() ? note.simple_text : draft[key].trim(),
        };
      });
  }

  function updateVoiceAvailability() {
    let queue = synthesisQueue();
    mode = readingPreferences.sentenceMode;
    query('#sentence-mode').checked = mode;
    query('#sentence-highlight').checked = readingPreferences.sentenceHighlight;
    query('#sentence-panel').hidden = !mode;
    if (mode) {
      const sentences = splitQueue(queue);
      sentenceIndex = Math.max(0, Math.min(sentenceIndex, sentences.length - 1));
      const current = sentences[sentenceIndex];
      query('#sentence-text').textContent = current?.text || '';
      query('#sentence-text').classList.toggle('sentence-mark', readingPreferences.sentenceHighlight);
      query('#sentence-position').textContent = current ? `${current.title} · Πρόταση ${sentenceIndex + 1} από ${sentences.length}` : 'Δεν υπάρχει κείμενο.';
      action('prev-sentence').disabled = sentenceIndex === 0;
      action('next-sentence').disabled = sentenceIndex >= sentences.length - 1;
      queue = current ? [sentenceAudio(current)] : [];
    }
    const available = canSpeak && queue.length > 0;
    const messages = [canSpeak ? 'Συνθετική φωνή OpenAI. Το επιλεγμένο κείμενο αποστέλλεται για εκφώνηση.' : 'Η εκφώνηση OpenAI δεν είναι διαθέσιμη.'];
    if (selectedSpeech === diagramSpeech.key) {
      if (!queue.length) messages.push('Η περιγραφή διαγράμματος και η επεξήγηση δεν έχουν κείμενο για ανάγνωση.');
      else if (!draft.diagram.trim()) messages.push('Η περιγραφή διαγράμματος δεν έχει κείμενο για ανάγνωση.');
      else if (!draft.explanation.trim()) messages.push('Η επεξήγηση δεν έχει κείμενο για ανάγνωση.');
    } else if (!queue.length && selectedSpeech !== 'all') {
      messages.push('Η ενότητα δεν έχει κείμενο για ανάγνωση.');
    }
    setFeedback('voices', messages.join(' '), !canSpeak);
    action('repeat').disabled = !available;
    action('play').disabled = speechState === 'idle' && !available;
  }

  function selectSpeechSection(value) {
    sentenceIndex = 0;
    selectedSpeech = value;
    speechSection.value = value;
    stopSpeech();
    updateVoiceAvailability();
  }

  let readerAudioActive = false;
  function updateControls() {
    const usingAudio = active && (speechState === 'playing' || Boolean(recognizer));
    if (readerAudioActive !== usingAudio) {
      readerAudioActive = usingAudio;
      window.dispatchEvent(new CustomEvent('noima-reader-audio', {detail: usingAudio}));
    }
    boardControl('speak').textContent = playback?.board ? 'Διακοπή εκφώνησης' : 'Ακρόαση αποσπάσματος';
    const busy = Boolean(pending);
    for (const button of root.querySelectorAll('[data-action="save"]')) {
      button.setAttribute('aria-disabled', String(busy || !isDirty()));
    }
    for (const textarea of root.querySelectorAll('textarea')) textarea.disabled = busy;
    const quizQuestions = note.quiz?.questions || [];
    const hasMaterial = Boolean(draft.transcription.trim() || draft.diagram.trim() || draft.explanation.trim());
    query('.reader-edit-actions [data-action="save"]').hidden = !editing && !isDirty() && document.activeElement !== action('save');
    for (const key of ['transcription', 'diagram']) {
      query(`[data-jump="reader-title-${key}"]`).hidden = !readingPreferences.boardTextShortcuts || !draft[key].trim();
    }
    const sharedChat = note.kind === 'image' && note.pages > 1;
    query('#chat-launcher').hidden = !hasMaterial && !sharedChat;
    if (!hasMaterial && !sharedChat && query('#lesson-chat').matches(':popover-open')) query('#lesson-chat').hidePopover();
    const chatHelp = !ctx.session?.configured ? 'Η συνομιλία χρειάζεται σύνδεση με υπηρεσία AI.'
      : materialChanged() ? 'Αποθήκευσε τις αλλαγές στο μάθημα για να ρωτήσεις.'
      : `Η ερώτηση, η πρόσφατη συνομιλία και ${sharedChat ? 'το κείμενο από τις εικόνες' : 'το κείμενο της σημείωσης'} αποστέλλονται στην υπηρεσία ${ctx.session.aiProvider}. Η συζήτηση διαρκεί όσο μένει ανοιχτή η σημείωση.`;
    query('#chat-help').textContent = chatHelp;
    query('#chat-form').hidden = !ctx.session?.configured;
    query('#chat-question').readOnly = Boolean(chatRequest) || materialChanged();
    query('#chat-form button').disabled = busy || Boolean(chatRequest) || !ctx.session?.configured || materialChanged();
    query('#ai-quiz').hidden = !hasMaterial && !quizQuestions.length;
    query('[data-jump="ai-quiz"]').hidden = query('#ai-quiz').hidden;
    const canListen = hasMaterial || Boolean(draft.personal.trim());
    query('.reader-listen').hidden = !canListen;
    query('[data-jump="reader-listen-title"]').hidden = !canListen;
    action('quiz').disabled = !ctx.session?.configured || !hasMaterial;
    action('quiz').setAttribute('aria-disabled', String(busy || action('quiz').disabled));
    action('grade').disabled = busy || !ctx.session?.configured || !quizQuestions.length ||
      !quizQuestions.every(q => study.quizAnswers?.[q]?.trim());
    for (const feedback of root.querySelectorAll('[data-quiz-feedback]')) {
      const index = Number(feedback.dataset.quizFeedback);
      feedback.hidden = !feedback.textContent || note.quiz.answers?.[index] !== study.quizAnswers?.[quizQuestions[index]]?.trim();
    }
    action('delete-note').hidden = !editing;
    action('delete-note').disabled = busy;
    action('edit').disabled = busy;
    action('edit').querySelector('span').textContent = editing ? 'Τέλος επεξεργασίας' : 'Επεξεργασία';
    action('dictate').disabled = busy || !canDictate;
    dictationLanguage.disabled = busy || Boolean(recognizer);
    action('dictate').querySelector('span').textContent = recognizer ? 'Διακοπή υπαγόρευσης' : 'Υπαγόρευση';
    updateVoiceAvailability();
    action('stop').disabled = speechState === 'idle';
    const play = speechState === 'playing' ? ['pause', 'Παύση'] : ['play', speechState === 'paused' ? 'Συνέχεια' : 'Αναπαραγωγή'];
    action('play').innerHTML = `${icon(play[0], 19)} <span>${play[1]}</span>`;
    if (pageSummary) {
      const label = ' · Σελίδα ' + page;
      query('[data-reading-section="transcription"] [data-transcription-page]').textContent = label;
      query('#speech-page').textContent = label;
      const message = draft.transcription.trim() ? 'Μεταγραφή σελίδας ' + page + ' από ' + note.pages + '.'
        : 'Δεν υπάρχει ακόμη μεταγραφή για τη σελίδα ' + page + '.';
      if (query('#pdf-material-status').textContent !== message) query('#pdf-material-status').textContent = message;
      action('previous').disabled = busy || page <= 1;
      action('next').disabled = busy || page >= note.pages;
      const pageInput = query('#reader-page');
      pageInput.disabled = busy;
      if (document.activeElement !== pageInput) pageInput.value = page;
    }
    if (action('add-image')) {
      const multiple = note.pages > 1;
      const add = action('add-image');
      const atLimit = note.pages >= note.image_limit;
      add.disabled = busy || atLimit;
      if (atLimit && !add.dataset.limitReached) {
        add.textContent = `Όριο ${note.image_limit} εικόνων`;
        add.dataset.limitReached = 'true';
      }
      for (const [name, atEnd] of [['previous-image', page <= 1], ['next-image', page >= note.pages]]) {
        const button = action(name);
        button.hidden = !multiple;
        button.disabled = busy || atEnd;
      }
      const picker = query('#reader-image-page');
      picker.hidden = !multiple;
      picker.disabled = busy;
      if (picker.options.length !== note.pages) {
        picker.replaceChildren(...Array.from({length: note.pages}, (_, index) => new Option(`Εικόνα ${index + 1}`, index + 1)));
      }
      picker.value = page;
      const position = query('[data-image-position]');
      const label = multiple ? `Εικόνα ${page} από ${note.pages}` : '';
      if (position.textContent !== label) position.textContent = label;
    }
    const [readLabel, overlayLabel, jumpLabel] = materialLabels();
    const readButton = action('read-board');
    if (readButton.dataset.label !== readLabel) {
      readButton.dataset.label = readLabel;
      readButton.innerHTML = `${icon('book', 18)} ${readLabel}`;
    }
    query('#board-toggle').textContent = overlayLabel;
    query('#expanded-overlay').textContent = overlayLabel;
    query('[data-jump="reader-title-transcription"]').textContent = jumpLabel;
    query('[data-original="view"]').href = `${endpoint}/original?view=1&page=${page}`;
    query('[data-original="download"]').href = `${endpoint}/original?page=${page}`;
    const filename = query('.reader-filename');
    if (filename) filename.textContent = note.filename;
    const type = query('#reader-material-type');
    if (type) {
      type.value = note.material_type;
      type.disabled = busy;
    }
    action('expand').disabled = !previewReady;
    action('describe').hidden = !draft.diagram.trim() || (pageSummary && page !== note.page);
    action('listen-diagram').hidden = !canSpeak || (!draft.diagram.trim() && !draft.explanation.trim());
    if (note.canStraighten) query('#straighten-board').disabled = busy;
    action('crop').disabled = busy || !previewReady;
    action('review-crop').hidden = note.sample || note.kind !== 'image' || note.canStraighten || cropOpen;
    action('review-crop').disabled = action('crop').disabled;
    action('crop').setAttribute('aria-expanded', String(cropOpen));
    action('crop').querySelector('span').textContent = cropOpen ? 'Κλείσιμο περικοπής' : 'Επιλογή περιοχής';
    action('reset-crop').disabled = busy || !hasCrop();
    for (const input of root.querySelectorAll('[data-crop-index]')) input.disabled = busy;
    action('analyze').setAttribute('aria-disabled', String(busy));
    action('analyze').setAttribute('aria-busy', String(pending === 'analysis'));
    const analyzed = note.transcription || note.diagram || note.explanation;
    action('find-board').hidden = note.sample || note.kind !== 'image' || !analyzed;
    action('find-board').disabled = busy || hasCrop();
    let analyzeLabel = analyzed ? 'Νέα ανάλυση' : 'Ανάλυση υλικού';
    if (analysisFailed) analyzeLabel = 'Επανάληψη ανάλυσης';
    if (pending === 'analysis') analyzeLabel = 'Ανάλυση σε εξέλιξη…';
    action('analyze').innerHTML = `${icon(pending === 'analysis' ? 'loader' : 'refresh', 18)} ${analyzeLabel}`;
    query('.reader-result-page').textContent = pageSummary && analyzed && page !== note.page
      ? `Η αποθηκευμένη ανάλυση αφορά τη σελίδα ${note.page}.` : '';
    query('.reader-analysis-target').textContent = [
      note.kind === 'pdf' ? `Σελίδα ${page}` : '',
      hasCrop() ? 'Επιλεγμένη περιοχή' : '',
    ].filter(Boolean).join(' · ');
  }

  function updateCrop() {
    for (const input of root.querySelectorAll('[data-crop-index]')) input.value = crop[Number(input.dataset.cropIndex)];
    cropBox.hidden = !previewReady || (!cropOpen && !hasCrop());
    cropBox.style.left = `${crop[0]}%`;
    cropBox.style.top = `${crop[1]}%`;
    cropBox.style.width = `${crop[2] - crop[0]}%`;
    cropBox.style.height = `${crop[3] - crop[1]}%`;
    preview.classList.toggle('reader-crop-active', cropOpen);
    query('#reader-crop-controls').hidden = !cropOpen;
    syncBoard();
    updateControls();
  }

  function syncBoard() {
    action('read-board').disabled = !previewReady || cropOpen || straightened !== Boolean(note.straightened) || !readingRegions(note, page).length;
    const regions = boardRegions(note, page);
    const available = previewReady && !cropOpen && straightened === Boolean(note.straightened) && regions.length > 0;
    const toggle = query('#board-toggle');
    toggle.hidden = !available;
    const layer = query('.reader-preview .board-layer');
    layer.hidden = !available || toggle.getAttribute('aria-pressed') !== 'true';
    const selection = query('.reader-source .board-selection');
    selection.textContent = '';
    drawBoard(layer, layer.hidden ? [] : regions, index => {
      selection.textContent = regions[index].text;
      for (const button of layer.children) button.setAttribute('aria-pressed', String(Number(button.dataset.region) === index));
    }, true);
  }

  query('#board-toggle').onclick = event => {
    const toggle = event.currentTarget;
    toggle.setAttribute('aria-pressed', String(toggle.getAttribute('aria-pressed') !== 'true'));
    syncBoard();
  };

  function syncFocus(section) {
    const control = query('#focus-section');
    if (section) control.value = section;
    const enabled = readingPreferences.focusSection;
    query('#focus-section-controls').hidden = !enabled;
    for (const card of root.querySelectorAll('[data-reading-section]')) {
      const key = card.dataset.readingSection;
      card.hidden = (enabled && key !== control.value) || (!editing && key !== 'personal' && !draft[key].trim() && !(key === 'explanation' && (draft.transcription.trim() || draft.diagram.trim())));
    }
  }

  function imageDescription() {
    return note.kind === 'pdf' ? `Προεπισκόπηση σελίδας ${page} του PDF` : straightened ? 'Προεπισκόπηση περικομμένου υλικού' : 'Προεπισκόπηση αρχικής εικόνας';
  }

  function loadPreview(retry = false) {
    previewReady = false;
    preview.setAttribute('aria-busy', 'true');
    action('retry-preview').hidden = true;
    cropOpen = false;
    updateCrop();
    setFeedback('preview', 'Φόρτωση προεπισκόπησης…');
    const img = document.createElement('img');
    img.alt = imageDescription();
    img.draggable = false;
    img.addEventListener('load', () => {
      if (!active || img.parentElement !== previewImage) return;
      previewReady = true;
      preview.setAttribute('aria-busy', 'false');
      let feedback = '';
      if (note.canStraighten && !note.straightened) {
        feedback = straightened ? 'Η ανάλυση θα χρησιμοποιήσει την περικομμένη εικόνα.' : 'Η ανάλυση θα χρησιμοποιήσει την αρχική φωτογραφία.';
      } else if (!note.sample && note.kind === 'image' && !note.canStraighten) {
        feedback = 'Εμφανίζεται η πλήρης φωτογραφία επειδή δεν επιβεβαιώθηκαν όρια περικοπής.';
      }
      if (!note.sample && note.kind === 'image' && note.transcription && !boardRegions(note, page).length) {
        feedback = [feedback, 'Η μεταγραφή είναι διαθέσιμη. Δεν υπάρχουν αρκετά αξιόπιστες θέσεις για προβολή πάνω στην εικόνα.'].filter(Boolean).join(' ');
      }
      setFeedback('preview', feedback);
      updateCrop();
    });
    img.addEventListener('error', () => {
      if (!active || img.parentElement !== previewImage) return;
      img.remove();
      preview.setAttribute('aria-busy', 'false');
      action('retry-preview').hidden = false;
      setFeedback('preview', 'Η προεπισκόπηση δεν είναι διαθέσιμη.', true);
    });
    previewImage.replaceChildren(img);
    const retryKey = retry ? `&attempt=${++previewAttempt}` : '';
    img.src = `${endpoint}/preview?page=${page}&straightened=${Number(straightened)}${retryKey}`;
  }

  async function choosePage(value) {
    const next = Number.isInteger(value) ? Math.max(1, Math.min(note.pages, value)) : page;
    const pageInput = query('#reader-page');
    if (pageInput) pageInput.value = page;
    if (next === page || pending) return;
    if (isDirty()) {
      await save();
      if (!active || isDirty()) return;
    }
    stopDictation();
    stopSpeech();
    pending = 'page';
    updateControls();
    try {
      const updated = await api(endpoint + '/page', {method: 'POST', body: {page: next, version: note.version}});
      if (!active) return;
      activateMaterial(updated);
    } catch (error) {
      if (active) setFeedback('preview', error.message, true);
    } finally {
      pending = '';
      if (active) updateControls();
    }
  }

  function activateMaterial(updated) {
    page = updated.page;
    straightened = Boolean(updated.straightened);
    sentenceIndex = 0;
    analysisFailed = false;
    crop = [...fullCrop];
    drag = null;
    editing = false;
    previewReady = false;
    query('#board-toggle').setAttribute('aria-pressed', 'false');
    query('#straighten-board').checked = straightened;
    query('#straighten-board').parentElement.hidden = !updated.canStraighten;
    setFeedback('analysis', '');
    replaceNote(updated);
    setReadingOrder(!(note.transcription || note.diagram || note.explanation));
    loadPreview();
  }

  function replaceNote(updated) {
    const index = ctx.library?.notes?.findIndex((item) => String(item.id) === String(updated.id));
    if (index >= 0) ctx.library.notes[index] = updated;
    const firstResult = !(note.transcription || note.diagram || note.explanation)
      && Boolean(updated.transcription || updated.diagram || updated.explanation);
    if (['explanation','diagram','transcription','page','unit','title'].some(key => updated[key] !== note[key])) {
      chatRequest?.abort();
      chatRequest = null;
      if (updated.kind !== 'image' || updated.pages < 2) {
        chatHistory = [];
        query('#chat-log').replaceChildren();
      }
      setFeedback('chat', '');
    }
    note = updated;
    if (firstResult) {
      setReadingOrder(false);
      query('.source-tools').open = false;
    }
    draft = contentOf(note);
    syncBoard();
    study = JSON.parse(note.study_data || '{}');
    query('.reader-sample').hidden = !note.sample;
    renderContent();
    syncFocus();
  }

  function changedFields() {
    const changes = Object.fromEntries(Object.entries(draft).filter(([key, value]) => value !== (note[key] ?? '')));
    const data = JSON.stringify(study);
    if (data !== (note.study_data || '{}')) changes.study_data = data;
    return changes;
  }

  async function save() {
    if (!isDirty() || pending) return;
    stopDictation();
    pending = 'save';
    setFeedback('save', 'Αποθήκευση αλλαγών…');
    updateControls();
    try {
      const updated = await api(endpoint, { method: 'PATCH', body: { version: note.version, ...changedFields() } });
      if (!active) return;
      replaceNote(updated);
      setFeedback('save', 'Οι αλλαγές αποθηκεύτηκαν.');
    } catch (error) {
      if (active) setFeedback('save', error.message || 'Η αποθήκευση απέτυχε. Δοκιμάστε ξανά.', true);
    } finally {
      pending = '';
      if (active) updateControls();
    }
  }

  async function analyze(findBoard = false) {
    if (pending) return;
    if (isDirty()) {
      setFeedback('analysis', 'Αποθηκεύστε τις αλλαγές σας πριν από τη νέα ανάλυση.', true);
      return;
    }
    if ((note.transcription || note.diagram || note.explanation) && !window.confirm('Η νέα ανάλυση θα αντικαταστήσει τη μεταγραφή, την περιγραφή διαγράμματος, την επεξήγηση και το κουίζ. Θέλετε να συνεχίσετε;')) return;
    stopDictation();
    pending = 'analysis';
    setFeedback('analysis', 'Γίνεται ανάλυση του υλικού. Μπορεί να χρειαστεί λίγο χρόνο.');
    updateControls();
    try {
      const body = { version: note.version, page };
      if (findBoard) body.findBoard = true;
      if (note.canStraighten) body.straightened = straightened;
      if (hasCrop()) body.crop = crop.map((value) => value / 100);
      const updated = await api(`${endpoint}/analyze`, { method: 'POST', body });
      if (!active) return;
      stopSpeech();
      straightened = Boolean(updated.straightened);
      replaceNote(updated);
      query('.source-tools').open = false;
      syncFocus('transcription');
      query('#reader-title-transcription').focus();
      const toggle = query('#straighten-board');
      toggle.parentElement.hidden = !note.canStraighten;
      toggle.checked = straightened;
      if (note.kind === 'image' && !body.crop) loadPreview(true);
      analysisFailed = false;
      const completion = note.quiz?.questions?.length === 3 || note.sample ? 'Η ανάλυση ολοκληρώθηκε.' : 'Η ανάλυση αποθηκεύτηκε. Για τις τρεις ερωτήσεις, επίλεξε «Δημιουργία κουίζ».';
      setFeedback('analysis', updated.cropFallback ? `Η περικοπή δεν έδωσε αναγνώσιμο κείμενο. Χρησιμοποιήθηκε η αρχική φωτογραφία. ${completion}` : completion);
    } catch (error) {
      if (active) {
        analysisFailed = true;
        setFeedback('analysis', error.message || 'Η ανάλυση απέτυχε. Δοκιμάστε ξανά.', true);
      }
    } finally {
      pending = '';
      if (active) updateControls();
    }
  }

  function stopSpeech() {
    const run = playback;
    playback = null;
    speechState = 'idle';
    if (run) {
      run.part?.stop();
      run.audio.pause();
      run.audio.removeAttribute('src');
      run.audio.load();
    }
    setFeedback('speech', '');
    updateControls();
  }

  function isCurrentPart(run, part) {
    return active && playback === run && run.part === part;
  }

  function finishSpeechPart(run) {
    run.part = null;
    run.index += 1;
    playNextSpeechPart(run);
  }

  async function playCloudSpeech(run, chunk) {
    const audio = run.audio;
    const request = new AbortController();
    let url, requestTimeout;
    function release() {
      audio.onended = audio.onerror = null;
      if (url) URL.revokeObjectURL(url);
      url = null;
    }
    const part = {
      stop() {
        clearTimeout(requestTimeout);
        request.abort();
        audio.pause();
        release();
      },
      pause() { audio.pause(); },
      resume() {
        if (!url) return;
        audio.play().then(() => {
          if (isCurrentPart(run, part) && speechState === 'playing') setFeedback('speech', `Ανάγνωση: ${chunk.title}`);
        }).catch(() => { if (speechState === 'playing' && audio.paused) fail(); });
      },
    };
    function fail() {
      if (!isCurrentPart(run, part)) return;
      stopSpeech();
      setFeedback('speech', 'Η εκφώνηση OpenAI απέτυχε. Δοκιμάστε ξανά.', true);
    }
    run.part = part;
    setFeedback('speech', 'Ετοιμασία εκφώνησης…');
    requestTimeout = window.setTimeout(fail, 50000);
    try {
      const key = JSON.stringify([chunk.language, chunk.text]);
      let buffer = audioCache.get(key);
      if (!buffer) {
        const response = await fetch('/api/speech', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({text: chunk.text, language: chunk.language}), signal: request.signal,
        });
        if (!response.ok) throw new Error();
        buffer = await response.blob();
        if (!isCurrentPart(run, part)) return;
        if (audioCache.size >= 12) audioCache.delete(audioCache.keys().next().value);
        audioCache.set(key, buffer);
      }
      if (!isCurrentPart(run, part)) return;
      window.clearTimeout(requestTimeout);
      url = URL.createObjectURL(buffer);
      audio.src = url;
      audio.preservesPitch = true;
      audio.playbackRate = speechRate;
      audio.onerror = fail;
      audio.onended = () => {
        if (!isCurrentPart(run, part)) return;
        release();
        finishSpeechPart(run);
      };
      if (speechState === 'playing') part.resume();
    } catch {
      fail();
    }
  }

  function playNextSpeechPart(run) {
    if (!active || playback !== run || speechState !== 'playing') return;
    if (run.index < run.chunks.length) {
      playCloudSpeech(run, run.chunks[run.index]);
      return;
    }
    stopSpeech();
    setFeedback('speech', 'Η ακρόαση ολοκληρώθηκε.');
  }

  function sentenceAudio(item) {
    if (!/[=≈≤≥]/u.test(item.text)) return item;
    const words = study.equations?.[item.text] ?? formulaReading(item.text, note);
    if (!words.trim()) return item;
    return {...item, text: words, language: 'el'};
  }

  function splitQueue(queue) {
    return queue.flatMap(item => sentenceList(item.text, item.language).map(text => ({...item, text})));
  }

  function playSentence(offset) {
    stopSpeech();
    sentenceIndex += offset;
    updateControls();
    playSpeech();
  }

  function playSpeech(override) {
    if (speechState === 'playing') {
      speechState = 'paused';
      playback.part?.pause();
      setFeedback('speech', 'Η αναπαραγωγή βρίσκεται σε παύση.');
      updateControls();
      return;
    }
    if (speechState === 'paused') {
      speechState = 'playing';
      setFeedback('speech', 'Η αναπαραγωγή συνεχίζεται.');
      updateControls();
      if (playback.part) playback.part.resume();
      else playNextSpeechPart(playback);
      return;
    }
    let queue = override || synthesisQueue();
    if (!override && mode) {
      queue = splitQueue(queue).slice(sentenceIndex, sentenceIndex + 1).map(sentenceAudio);
    }
    if (!canSpeak || !queue.length) {
      updateVoiceAvailability();
      return;
    }
    stopDictation();
    const run = { board: Boolean(dialog.open && !boardCard.hidden && override), chunks: queue.flatMap(speechChunks), index: 0, part: null, audio: null };
    try {
      // Unlock the same media element during the Play gesture on mobile browsers.
      run.audio = new Audio("data:audio/wav;base64,UklGRjQAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YRAAAAAAAAAAAAAAAAAAAAAAAAAA");
      run.audio.play().catch(() => {});
    } catch {
      setFeedback('speech', 'Η συσκευή δεν ξεκίνησε την αναπαραγωγή.', true);
      return;
    }
    playback = run;
    speechState = 'playing';
    updateControls();
    playNextSpeechPart(run);
  }

  function stopDictation() {
    if (!recognizer) return;
    const current = recognizer;
    recognizer = null;
    current.abort();
    setFeedback('dictate', 'Η υπαγόρευση σταμάτησε.');
    updateControls();
  }

  async function dictate(target = field('personal')) {
    if (!canDictate || pending) return;
    if (recognizer) {
      recognizer.stop();
      return;
    }
    stopSpeech();
    let stream, recorder, timer;
    const controller = new AbortController();
    const language = personalLanguage;
    function release() {
      clearTimeout(timer);
      stream?.getTracks().forEach(track => track.stop());
    }
    const current = {
      stop() {
        if (recorder?.state === 'recording') recorder.stop();
      },
      abort() {
        controller.abort();
        current.stop();
        release();
      },
    };
    recognizer = current;
    updateControls();
    try {
      stream = await navigator.mediaDevices.getUserMedia({audio:true});
      if (controller.signal.aborted) return;
      recorder = new MediaRecorder(stream, {mimeType: recordingType, audioBitsPerSecond: 64000});
      const chunks = [];
      const blob = await new Promise((resolve, reject) => {
        recorder.ondataavailable = event => chunks.push(event.data);
        recorder.onerror = () => reject(new Error());
        recorder.onstop = () => resolve(new Blob(chunks, {type: recordingType}));
        recorder.start();
        timer = setTimeout(current.stop, 120000);
        setFeedback('dictate', 'Ηχογράφηση για μεταγραφή μέσω OpenAI. Πατήστε διακοπή όταν τελειώσετε.');
      });
      release();
      if (controller.signal.aborted) return;
      setFeedback('dictate', 'Μεταγραφή από την OpenAI…');
      const response = await fetch('/api/transcribe', {
        method: 'POST', headers: {'Content-Type': recordingType, 'X-Audio-Language': language},
        body: blob, signal: controller.signal,
      });
      if (!response.ok) throw new Error();
      const {text} = await response.json();
      if (!active || recognizer !== current || !target?.isConnected) return;
      if (text) {
        target.value += (target.value && !/\s$/.test(target.value) ? ' ' : '') + text;
        target.dispatchEvent(new Event('input', {bubbles:true}));
      }
      setFeedback('dictate', text ? 'Η υπαγόρευση προστέθηκε.' : 'Δεν ανιχνεύτηκε ομιλία.');
    } catch (error) {
      if (!controller.signal.aborted) setFeedback('dictate', error.name === 'NotAllowedError'
        ? 'Δεν δόθηκε πρόσβαση στο μικρόφωνο.' : 'Η υπαγόρευση απέτυχε. Δοκιμάστε ξανά.', true);
    } finally {
      release();
      if (recognizer === current) {
        recognizer = null;
        updateControls();
      }
    }
  }

  function resizeExpandedPreview() {
    const image = dialogContent.querySelector('img');
    if (!dialog.open || !image) return;
    const ratio = Number(image.getAttribute('width')) / Number(image.getAttribute('height'));
    const fit = Math.min(dialogContent.offsetWidth, dialogContent.offsetHeight * ratio);
    image.parentElement.style.width = `${Math.floor(fit * Number(previewZoom.value) / 100)}px`;
  }

  function syncPreviewZoom() {
    previewZoom.value = readingPreferences.imageZoom;
    previewLight.value = readingPreferences.imageLight;
    resizeExpandedPreview();
  }

  function syncReadingPreferences() {
    if (lastSimplePreference !== readingPreferences.simpleReading) {
      lastSimplePreference = readingPreferences.simpleReading;
      if (playback) stopSpeech();
      syncSimpleReading();
    }
    syncFocus();
    syncPreviewZoom();
    if (mode !== readingPreferences.sentenceMode) {
      sentenceIndex = 0;
      stopSpeech();
    }
    updateControls();
    const nextRate = Number(readingPreferences.speechRate ?? 1);
    if (speechRate !== nextRate && playback) {
      stopSpeech();
      setFeedback('speech', 'Επιλέξτε Αναπαραγωγή για τη νέα ταχύτητα.');
    }
    speechRate = nextRate;
  }

  const previewResize = new ResizeObserver(resizeExpandedPreview);
  previewResize.observe(dialogContent, { box: 'border-box' });
  previewZoom.addEventListener('change', () => setReadingPreference('imageZoom', previewZoom.value));
  previewLight.addEventListener('change', () => setReadingPreference('imageLight', previewLight.value));
  function stopReaderVoice() { stopDictation(); stopSpeech(); }
  window.addEventListener('noima-command-start', stopReaderVoice);
  window.addEventListener('noima-preferences', syncReadingPreferences);

  function selectBoardRegion(index, reveal = false) {
    if (index < 0 || index >= boardPage.length) return;
    if (index !== boardIndex && playback?.board) stopSpeech();
    boardIndex = index;
    const region = boardPage[index];
    const text = query('.board-text');
    text.lang = note.language || 'el';
    const formulaWords = formulaReading(region.text, note);
    showBoardText(text, region.text, formulaWords);
    query('.board-position').textContent = region.left == null
      ? 'Μεταγραφή χωρίς θέση στην εικόνα' : `Απόσπασμα ${index + 1} από ${boardPage.length}`;
    boardControl('prev').setAttribute('aria-disabled', String(index === 0));
    boardControl('next').setAttribute('aria-disabled', String(index === boardPage.length - 1));
    const targets = dialogContent.querySelectorAll('.board-label');
    for (const [position, button] of targets.entries()) {
      button.setAttribute('aria-pressed', String(position === index));
    }
    if (reveal && targets[index] && Number(previewZoom.value) > 100) {
      const target = targets[index];
      dialogContent.scrollTo(target.offsetLeft + target.offsetWidth / 2 - dialogContent.clientWidth / 2,
        target.offsetTop + target.offsetHeight / 2 - dialogContent.clientHeight / 2);
    }
    const toggle = boardControl('excerpt');
    toggle.hidden = region.left == null;
    const excerpt = query('#board-excerpt');
    excerpt.hidden = toggle.hidden || toggle.getAttribute('aria-expanded') !== 'true';
    if (!excerpt.hidden) showExcerpt(excerpt, boardImage, region);
  }

  function changeBoardSize(offset) {
    boardSize = Math.max(0, Math.min(boardTextSizes.length - 1, boardSize + offset));
    boardCard.style.setProperty('--board-text-size', `${boardTextSizes[boardSize]}rem`);
    boardControl('smaller').setAttribute('aria-disabled', String(boardSize === 0));
    boardControl('larger').setAttribute('aria-disabled', String(boardSize === boardTextSizes.length - 1));
  }

  boardControl('speak').disabled = !canSpeak;
  boardControl('speak').onclick = () => {
    if (playback?.board) { stopSpeech(); return; }
    const region = boardPage[boardIndex];
    if (!region) return;
    stopSpeech();
    playSpeech([sentenceAudio({title: materialLabels()[3], text: region.text, language: note.language || 'el'})]);
  };
  dialog.addEventListener('close', () => { if (playback?.board) stopSpeech(); });
  boardControl('prev').onclick = () => selectBoardRegion(boardIndex - 1, true);
  boardControl('next').onclick = () => selectBoardRegion(boardIndex + 1, true);
  boardControl('smaller').onclick = () => changeBoardSize(-1);
  boardControl('larger').onclick = () => changeBoardSize(1);
  boardControl('excerpt').onclick = event => {
    const button = event.currentTarget;
    button.setAttribute('aria-expanded', String(button.getAttribute('aria-expanded') !== 'true'));
    selectBoardRegion(boardIndex);
  };

  async function expandPreview(readBoard = false) {
    let original = previewImage.querySelector('img');
    if (!original) return;
    if (typeof dialog.showModal !== 'function') {
      window.open(original.src, '_blank', 'noopener');
      return;
    }
    let readingNote = note;
    if (readBoard && !note.sample) {
      const requestedPage = page;
      const previousImage = original;
      try {
        // A tab can outlive a server-side correction to the saved coordinates.
        readingNote = await api(endpoint);
        if (!active || page !== requestedPage) return;
        if (readingNote.page !== requestedPage) {
          setFeedback('preview', 'Η σελίδα της σημείωσης άλλαξε σε άλλο παράθυρο. Άνοιξε ξανά τη σημείωση.', true);
          return;
        }
        if (readingNote.version !== note.version) {
          original = new Image();
          original.alt = previousImage.alt;
          original.src = `${endpoint}/preview?page=${requestedPage}&straightened=${Number(readingNote.straightened)}&v=${readingNote.version}`;
          await original.decode();
        }
      } catch (error) {
        if (active) setFeedback('preview', error.message || 'Δεν φορτώθηκε η ανάγνωση του υλικού.', true);
        return;
      }
      if (!active || dialog.open || page !== requestedPage || previewImage.querySelector('img') !== previousImage) return;
      if (!readingRegions(readingNote, page).length) {
        setFeedback('preview', 'Δεν υπάρχει διαθέσιμο κείμενο για αυτή τη σελίδα.');
        return;
      }
    }
    const image = original.cloneNode(true);
    image.width = original.naturalWidth;
    image.height = original.naturalHeight;
    dialogContent.style.setProperty('--board-image-ratio', `${image.width} / ${image.height}`);
    const canvas = document.createElement('div');
    canvas.className = 'board-canvas';
    canvas.append(image);
    const regions = !cropOpen && straightened === Boolean(readingNote.straightened) ? boardRegions(readingNote, page) : [];
    const layer = document.createElement('div');
    layer.id = 'expanded-board-layer';
    layer.className = 'board-layer';
    canvas.append(layer);
    dialogContent.replaceChildren(canvas);
    const overlay = query('#expanded-overlay');
    overlay.hidden = !regions.length;
    let showText = regions.length > 0 && query('#board-toggle').getAttribute('aria-pressed') === 'true';
    boardImage = original;
    function displayBoard(previous) {
      if (playback?.board) stopSpeech();
      const withCard = readBoard || showText;
      dialog.classList.toggle('board-reading', withCard);
      boardCard.hidden = !withCard;
      overlay.setAttribute('aria-pressed', String(showText));
      boardPage = showText ? regions : readBoard ? readingRegions(readingNote, page) : [];
      drawBoard(layer, boardPage, selectBoardRegion, showText);
      boardControl('excerpt').setAttribute('aria-expanded', 'false');
      boardControl('speech-status').textContent = canSpeak ? '' : 'Η εκφώνηση δεν είναι διαθέσιμη σε αυτή τη σύνδεση.';
      changeBoardSize(0);
      resizeExpandedPreview();
      if (boardPage.length) {
        let index = previous ? boardPage.indexOf(previous) : 0;
        if (index < 0 && previous.left != null) {
          const x = (previous.left + previous.right) / 2;
          const y = (previous.top + previous.bottom) / 2;
          index = boardPage.findIndex(region => region.left <= x && region.right >= x &&
            region.top <= y && region.bottom >= y);
        }
        selectBoardRegion(Math.max(0, index));
      }
    }
    overlay.onclick = () => { const previous = boardPage[boardIndex]; showText = !showText; displayBoard(previous); };
    dialog.querySelector('h2').textContent = readBoard ? materialLabels()[0] : 'Προεπισκόπηση αρχικού υλικού';
    dialog.showModal();
    const selected = preview.querySelector('.board-label[aria-pressed="true"]');
    displayBoard(selected && regions[Number(selected.dataset.region)]);
    syncPreviewZoom();
    dialogContent.scrollTo(0, 0);
    if (boardPage.length) selectBoardRegion(boardIndex, true);
  }

  const clickActions = {
    'add-image': async () => {
      if (pending || note.pages >= note.image_limit) return;
      if (isDirty()) {
        await save();
        if (!active || isDirty()) return;
      }
      stopSpeech();
      stopDictation();
      const target = note.pages + 1;
      openUpload(ctx.library.courses, String(note.course_id), updated => {
        if (!active) return;
        activateMaterial(updated);
        query('#reader-image-page').focus();
        if (updated.page !== target) choosePage(target);
        else if (ctx.session?.configured && !(note.transcription || note.diagram || note.explanation)) analyze();
      }, ctx.session?.aiProvider, ctx.session?.cameraUrl, note);
    },
    'previous-image': () => choosePage(page - 1),
    'next-image': () => choosePage(page + 1),
    'retry-simple': syncSimpleReading,
    async 'delete-note'() {
      if (pending || !window.confirm(`Να διαγραφεί οριστικά η σημείωση «${note.title}» μαζί με το αρχείο και τις απαντήσεις της;`)) return;
      pending = 'delete';
      updateControls();
      try {
        await api(endpoint, {method: 'DELETE', body: {version: note.version}});
        if (!active) return;
        deleted = true;
        ctx.notify('Η σημείωση διαγράφηκε.');
        ctx.navigate('library');
      } catch (error) {
        if (active) setFeedback('save', error.message, true);
      } finally {
        pending = '';
        if (active) updateControls();
      }
    },
    edit() {
      if (simpleVisible() && playback) stopSpeech();
      editing = !editing;
      renderContent();
      updateControls();
      syncFocus(editing ? 'transcription' : undefined);
      if (editing) field('transcription').focus();
    },
    save,
    analyze,
    'find-board': () => analyze(true),
    quiz: () => runQuiz('quiz'),
    grade: () => runQuiz('grade'),
    play: () => playSpeech(),
    repeat: () => playSentence(0),
    'next-sentence': () => playSentence(1),
    'prev-sentence': () => playSentence(-1),
    stop: stopSpeech,
    dictate,
    expand: () => expandPreview(),
    'read-board': () => expandPreview(true),
    describe() { syncFocus('diagram'); query('#reader-title-diagram').focus(); },
    'listen-diagram'() {
      if (selectedSpeech !== diagramSpeech.key) selectSpeechSection(diagramSpeech.key);
      speechSection.focus();
    },
    previous: () => choosePage(page - 1),
    next: () => choosePage(page + 1),
    'retry-preview': () => loadPreview(true),
    crop() {
      cropOpen = !cropOpen;
      updateCrop();
    },
    'review-crop'() {
      query('.source-tools').open = true;
      cropOpen = true;
      updateCrop();
      query('[data-crop-index="0"]').focus();
    },
    'reset-crop'() {
      crop = [...fullCrop];
      updateCrop();
      action('crop').focus();
      setFeedback('crop', 'Επαναφορά σε ολόκληρη την εικόνα.');
    },
  };

  root.addEventListener('click', (event) => {
    const jump = event.target.closest('button[data-jump]');
    if (jump) {
      if (jump.dataset.jump.startsWith('reader-title-')) syncFocus(jump.dataset.jump.slice('reader-title-'.length));
      const target = query('#' + jump.dataset.jump);
      if (target.tagName === 'DETAILS') {
        target.open = true;
        target.querySelector('summary').focus();
      } else {
        target.focus();
      }
      return;
    }
    const button = event.target.closest('button[data-action]');
    if (button && !button.disabled && button.getAttribute('aria-disabled') !== 'true') {
      clickActions[button.dataset.action]?.();
    }
  });
  root.addEventListener('input', (event) => {
    if (event.target.hasAttribute('data-quiz-index')) {
      const question = note.quiz.questions[Number(event.target.dataset.quizIndex)];
      study.quizAnswers = {...study.quizAnswers, [question]: event.target.value};
      setFeedback('quiz', '');
      updateControls();
      return;
    }
    const key = event.target.dataset.field;
    if (!key) return;
    draft[key] = event.target.value;
    setFeedback('save', '');
    updateControls();
  });
  root.addEventListener('change', (event) => {
    if (event.target.id === 'reader-material-type') changeMaterialType(event.target.value);
    if (event.target.id === 'straighten-board') {
      straightened = event.target.checked;
      crop = [...fullCrop];
      drag = null;
      loadPreview();
    }
    if (event.target.id === 'focus-section') syncFocus();
    if (event.target.id === 'sentence-mode') setReadingPreference('sentenceMode', event.target.checked);
    if (event.target.id === 'sentence-highlight') setReadingPreference('sentenceHighlight', event.target.checked);
    if (event.target.id === 'reader-page') choosePage(event.target.valueAsNumber);
    if (event.target.id === 'reader-image-page') choosePage(Number(event.target.value));
    if (event.target === speechSection) selectSpeechSection(speechSection.value);
    if (event.target === dictationLanguage) {
      personalLanguage = dictationLanguage.value;
      field('personal').lang = personalLanguage;
      if (canDictate) setFeedback('dictate', '');
      if (selectedSpeech === 'all' || selectedSpeech === 'personal') stopSpeech();
    }
    const index = event.target.dataset.cropIndex;
    if (index === undefined) return;
    const value = event.target.valueAsNumber;
    const next = [...crop];
    next[Number(index)] = value;
    if (!Number.isFinite(value) || value < 0 || value > 100 || next[2] <= next[0] || next[3] <= next[1]) {
      setFeedback('crop', 'Ορίστε μια περιοχή με θετικό πλάτος και ύψος, από 0 έως 100%.', true);
    } else {
      crop = next;
      setFeedback('crop', '');
    }
    updateCrop();
  });

  async function changeMaterialType(type) {
    if (pending || type === note.material_type) return;
    if (isDirty()) {
      await save();
      if (!active || isDirty()) return;
    }
    pending = 'material-type';
    updateControls();
    try {
      const updated = await api(endpoint, {method: 'PATCH', body: {version: note.version, material_type: type}});
      if (active) replaceNote(updated);
    } catch (error) {
      if (active) setFeedback('preview', error.message, true);
    } finally {
      pending = '';
      if (active) updateControls();
    }
  }

  function previewPoint(event) {
    const bounds = preview.getBoundingClientRect();
    return [
      Math.round(Math.max(0, Math.min(100, ((event.clientX - bounds.left) / bounds.width) * 100))),
      Math.round(Math.max(0, Math.min(100, ((event.clientY - bounds.top) / bounds.height) * 100))),
    ];
  }
  preview.addEventListener('pointerdown', (event) => {
    if (!cropOpen || !previewReady || pending || drag || event.button !== 0) return;
    drag = { id: event.pointerId, start: previewPoint(event), prior: [...crop] };
    preview.setPointerCapture(event.pointerId);
    setFeedback('crop', '');
  });
  function updateDrag(event) {
    if (!drag || drag.id !== event.pointerId) return;
    const [x, y] = previewPoint(event);
    const [left, top] = drag.start;
    if (x === left || y === top) return;
    crop = [Math.min(left, x), Math.min(top, y), Math.max(left, x), Math.max(top, y)];
    updateCrop();
  }
  preview.addEventListener('pointermove', updateDrag);
  preview.addEventListener('pointerup', (event) => {
    if (!drag || drag.id !== event.pointerId) return;
    updateDrag(event);
    drag = null;
  });
  preview.addEventListener('pointercancel', (event) => {
    if (!drag || drag.id !== event.pointerId) return;
    crop = drag.prior;
    drag = null;
    updateCrop();
  });

  function guardUnload(event) {
    if (!isDirty() && !pending) return;
    event.preventDefault();
    event.returnValue = '';
  }
  function cleanup() {
    stopLive();
    chatRequest?.abort();
    active = false;
    stopSpeech();
    stopDictation();
    previewResize.disconnect();
    window.removeEventListener('noima-command-start', stopReaderVoice);
    window.removeEventListener('noima-preferences', syncReadingPreferences);
    window.removeEventListener('beforeunload', guardUnload);
    root.remove();
  }
  cleanup.canLeave = () => deleted || (!isDirty() && !pending);
  window.addEventListener('beforeunload', guardUnload);
  renderContent();
  syncFocus();
  loadPreview();
  if (dictationUnavailable) setFeedback('dictate', dictationUnavailable, true);
  if (ctx.analyzeUpload && sourceFirst) analyze();
  return cleanup;
}
