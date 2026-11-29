import { readingPreferences } from "./preferences.js";
import { icon, notify } from "./ui.js";

const selector = 'a[href],button,input,textarea,select,summary,[tabindex]';
const clean = text => (text || '').replace(/\s+/gu, ' ').trim();
const normalized = text => clean(text).toLocaleLowerCase('el').normalize('NFD')
  .replace(/\p{M}/gu, '').replace(/[.,!;·;;?…]+$/u, '').trim();

export function greekFocusVoices() {
  return (window.speechSynthesis?.getVoices() || []).filter(voice => /^el(?:[-_]|$)/i.test(voice.lang));
}

function focusVoice() {
  const voices = greekFocusVoices();
  const chosen = voices.find(voice => voice.voiceURI && voice.voiceURI === readingPreferences.focusVoice);
  if (chosen) return chosen;
  const local = voices.filter(voice => voice.localService);
  return local.find(voice => /premium|enhanced|neural|natural/i.test(voice.name))
    || local.find(voice => !/espeak/i.test(voice.name)) || local[0];
}

function controlText(el) {
  if (!el.matches('a,button,summary,label')) return '';
  const copy = el.cloneNode(true);
  copy.querySelectorAll('[aria-hidden="true"],[hidden],svg,input,select,textarea').forEach(node => node.remove());
  return clean(copy.textContent);
}

function nameOf(el) {
  const references = (el.getAttribute('aria-labelledby') || '').split(/\s+/u)
    .map(id => document.getElementById(id)?.textContent || '').join(' ');
  const labels = Array.from(el.labels || [], controlText);
  return clean(references) || clean(el.getAttribute('aria-label')) || clean(labels.join(' '))
    || controlText(el) || clean(el.title);
}

function description(el) {
  const name = nameOf(el);
  if (!name) return '';
  const role = el.matches('a[href]') ? 'σύνδεσμος' : el.matches('button') ? 'κουμπί'
    : el.matches('select') ? 'λίστα επιλογών' : el.matches('input[type=checkbox]') ? 'πλαίσιο επιλογής'
    : el.matches('input,textarea') ? 'πεδίο' : el.matches('summary') ? 'ενότητα' : '';
  const pressed = el.getAttribute('aria-pressed') ?? (el.matches('input[type=checkbox]') ? String(el.checked) : null);
  const expanded = el.getAttribute('aria-expanded') ?? (el.matches('summary') ? String(el.parentElement.open) : null);
  return [name, role, pressed === null ? '' : pressed === 'true' ? 'ενεργό' : 'ανενεργό',
    expanded === null ? '' : expanded === 'true' ? 'ανοιχτό' : 'κλειστό',
    el.matches('select') ? el.selectedOptions[0]?.textContent : '',
    ...(el.getAttribute('aria-describedby') || '').split(/\s+/u).map(id => id && clean(document.getElementById(id)?.textContent))].filter(Boolean).join(', ').slice(0, 390);
}

function activeScope() {
  return document.activeElement?.closest('dialog[open]') || [...document.querySelectorAll('dialog[open]')].at(-1) || document.querySelector('[popover]:popover-open') || document;
}

function controls(scope) {
  return [...scope.querySelectorAll(selector)].filter(el => el.tabIndex >= 0 && el.getClientRects().length
    && !el.closest('[inert],[hidden],[aria-hidden="true"]') && !el.matches(':disabled')
    && getComputedStyle(el).visibility === 'visible');
}

// Use the microphone only as an analyser input; never route it to the speakers.
function stopAfterSpeech(stream, finish) {
  let context, monitor;
  function disconnect() {
    clearInterval(monitor);
    if (context && context.state !== 'closed') context.close().catch(() => {});
    context = null;
  }
  try {
    context = new AudioContext();
    const analyser = context.createAnalyser();
    analyser.fftSize = 1024;
    context.createMediaStreamSource(stream).connect(analyser);
    if (context.state === 'suspended') context.resume().catch(() => {});
    const samples = new Float32Array(analyser.fftSize);
    let voicedFrames = 0, lastVoice = 0, heardSpeech = false;
    monitor = setInterval(() => {
      if (context.state !== 'running') return;
      analyser.getFloatTimeDomainData(samples);
      let energy = 0;
      for (const sample of samples) energy += sample * sample;
      const now = performance.now();
      if (energy / samples.length > 0.012 ** 2) {
        lastVoice = now;
        if (++voicedFrames >= 3) heardSpeech = true;
      } else {
        voicedFrames = 0;
        if (heardSpeech && now - lastVoice >= 1500) finish();
      }
    }, 40);
  } catch {
    disconnect(); // The bounded recorder also works without Web Audio.
  }
  return disconnect;
}

export function installVoiceNavigation(cloudAvailable) {
  const trigger = document.querySelector('#voice-command');
  trigger.innerHTML = icon('mic', 18) + '<span>Φωνητική εντολή</span>';
  trigger.setAttribute('aria-label', 'Φωνητική εντολή');
  let recording, utterance, voiceStartTimer, focusTimer, tabNavigation = false, previousFocus;
  let readerAudioActive = false;
  let focusRequest, focusAudio, focusUrl;

  function report(message) {
    const scope = activeScope();
    if (scope === document) return notify(message);
    let status = scope.querySelector('[data-command-status]');
    if (!status) {
      status = document.createElement('p');
      status.dataset.commandStatus = '';
      status.setAttribute('role', 'status');
      scope.append(status);
    }
    status.textContent = message;
  }

  function silence() {
    clearTimeout(focusTimer);
    clearTimeout(voiceStartTimer);
    focusRequest?.abort();
    focusRequest = null;
    focusAudio?.pause();
    focusAudio = null;
    if (focusUrl) URL.revokeObjectURL(focusUrl);
    focusUrl = null;
    if (utterance) {
      utterance.onerror = null;
      utterance = null;
      window.speechSynthesis?.cancel();
    }
  }

  async function speakLocally(text) {
    const request = new AbortController();
    focusRequest = request;
    try {
      const response = await fetch('/api/focus-speech', {method: 'POST', signal: request.signal,
        headers: {'Content-Type': 'application/json'}, body: JSON.stringify({text})});
      if (!response.ok) throw new Error();
      const audio = await response.blob();
      if (request.signal.aborted) return;
      focusUrl = URL.createObjectURL(audio);
      focusAudio = new Audio(focusUrl);
      focusAudio.playbackRate = Number(readingPreferences.speechRate) || 1;
      focusAudio.preservesPitch = true;
      focusAudio.onended = () => { if (focusRequest === request) silence(); };
      await focusAudio.play();
    } catch {
      if (!request.signal.aborted) {
        silence();
        report('Η ελληνική εκφώνηση δεν ξεκίνησε. Έλεγξε ότι επιτρέπεται ο ήχος στη σελίδα.');
      }
    }
  }

  function speak(text) {
    const synth = window.speechSynthesis;
    const voice = focusVoice();
    if (!voice || !window.SpeechSynthesisUtterance) {
      speakLocally(text);
      return;
    }
    const line = new SpeechSynthesisUtterance(text);
    line.voice = voice;
    line.lang = voice.lang;
    line.rate = Number(readingPreferences.speechRate) || 1;
    utterance = line;
    const fallback = () => {
      if (utterance !== line) return;
      silence();
      speakLocally(text);
    };
    line.onstart = () => { if (utterance === line) clearTimeout(voiceStartTimer); };
    line.onerror = fallback;
    line.onend = () => {
      if (utterance === line) {
        clearTimeout(voiceStartTimer);
        utterance = null;
      }
    };
    voiceStartTimer = setTimeout(fallback, 1800);
    try { synth.speak(line); } catch { fallback(); }
  }

  function announce(el) {
    silence();
    if (!readingPreferences.speakFocus || !el || recording || readerAudioActive) return;
    const text = description(el);
    if (text) focusTimer = setTimeout(() => {
      if (document.activeElement === el) speak(text);
    }, 220);
  }

  function execute(text, origin, scope) {
    const words = normalized(text);
    const items = controls(scope);
    let target;
    if (words === 'κλεισιμο' && scope.matches?.('dialog[open], [popover]:popover-open')) {
      if (scope.matches('dialog')) scope.close();
      else scope.hidePopover();
      return;
    }
    if (['επομενο','προηγουμενο'].includes(words)) {
      const direction = words === 'επομενο' ? 1 : -1;
      const index = items.indexOf(origin);
      target = items[index < 0 ? (direction > 0 ? 0 : items.length - 1) : index + direction];
      if (!target) return report('Έφτασες στο τέλος αυτής της κατεύθυνσης.');
      previousFocus = target;
      target.focus();
      announce(target);
      return;
    }
    if (words.startsWith('επιλεξε ') && origin?.matches('select') && items.includes(origin)) {
      const label = words.slice('επιλεξε '.length);
      const options = [...origin.options].filter(option => !option.disabled && !option.closest('optgroup[disabled]')
        && normalized(option.textContent) === label);
      if (options.length !== 1) return report('Η επιλογή δεν βρέθηκε στη λίστα.');
      origin.selectedIndex = options[0].index;
      origin.focus();
      origin.dispatchEvent(new Event('input', {bubbles:true}));
      origin.dispatchEvent(new Event('change', {bubbles:true}));
      announce(origin);
      return;
    }
    if (words === 'ενεργοποιηση') target = origin;
    else if (words.startsWith('πατησε ')) {
      const label = words.slice('πατησε '.length).trim();
      const matches = items.filter(el => [nameOf(el), controlText(el), el.innerText, el.querySelector('strong')?.textContent]
        .some(name => normalized(name) === label));
      if (matches.length !== 1) return report('Ακούστηκε «' + clean(text).slice(0, 100) + '». Δεν βρέθηκε μοναδική επιλογή.');
      target = matches[0];
    }
    if (!target || !items.includes(target) || target.getAttribute('aria-disabled') === 'true')
      return report(words ? 'Ακούστηκε «' + clean(text).slice(0, 100) + '». Δοκίμασε «επόμενο» ή «πάτησε» και το όνομα ενός κουμπιού.' : 'Δεν ακούστηκε εντολή. Δοκίμασε ξανά.');
    target.focus();
    if (target.matches('a,button,summary,input[type=checkbox],input[type=radio],input[type=submit]')) target.click();
  }

  function cancelCommand() {
    const request = recording;
    recording = null;
    request?.abort();
  }

  async function command() {
    if (!readingPreferences.voiceControl) return;
    if (recording) {
      cancelCommand();
      report('Η εντολή ακυρώθηκε.');
      return;
    }
    const type = ['audio/webm','audio/mp4','audio/ogg'].find(t => window.MediaRecorder?.isTypeSupported(t));
    const scope = activeScope();
    const focused = document.activeElement;
    const origin = focused === trigger ? previousFocus : focused;
    const request = new AbortController();
    if (!cloudAvailable()) {
      const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
      if (!Recognition) return report('Για φωνητικές εντολές σε αυτόν τον browser, συνδέσου στον λογαριασμό σου.');
      const recognition = new Recognition();
      recognition.lang = 'el-GR';
      recording = request;
      silence();
      window.dispatchEvent(new Event('noima-command-start'));
      let timer;
      request.signal.addEventListener('abort', () => recognition.abort());
      function finish() {
        clearTimeout(timer);
        if (recording === request) recording = null;
      }
      recognition.onstart = () => {
        timer = setTimeout(() => recognition.stop(), 5000);
        report('Πες την εντολή σου τώρα.');
      };
      recognition.onresult = event => {
        finish();
        if (!request.signal.aborted && activeScope() === scope && document.activeElement === focused)
          execute(event.results[0][0].transcript, origin, scope);
      };
      recognition.onend = finish;
      recognition.onerror = () => { finish(); if (!request.signal.aborted) report('Η αναγνώριση της εντολής απέτυχε.'); };
      try { recognition.start(); } catch { finish(); report('Το μικρόφωνο δεν ξεκίνησε.'); }
      return;
    }
    if (!type || !navigator.mediaDevices?.getUserMedia) return report('Το μικρόφωνο δεν είναι διαθέσιμο σε αυτό το πρόγραμμα περιήγησης.');
    recording = request;
    let recorder, stream, timer, stopMonitor;
    const started = performance.now();
    let captureStart, captureEnd, sent;
    const release = () => {
      clearTimeout(timer);
      stopMonitor?.();
      if (recorder?.state === 'recording') {
        captureEnd = performance.now();
        recorder.stop();
      }
      stream?.getTracks().forEach(track => track.stop());
    };
    request.signal.addEventListener('abort', release);
    silence();
    window.dispatchEvent(new Event('noima-command-start'));
    try {
      stream = await navigator.mediaDevices.getUserMedia({audio:true});
      if (request.signal.aborted) return;
      recorder = new MediaRecorder(stream, {mimeType:type});
      const chunks = [];
      const audio = await new Promise((resolve, reject) => {
        recorder.ondataavailable = event => chunks.push(event.data);
        recorder.onerror = () => reject(new Error());
        recorder.onstop = () => resolve(new Blob(chunks, {type}));
        recorder.start();
        captureStart = performance.now();
        stopMonitor = stopAfterSpeech(stream, release);
        report('Πες την εντολή σου τώρα.');
        timer = setTimeout(release, 5000);
      });
      release();
      if (request.signal.aborted) return;
      report('Αναγνώριση εντολής…');
      sent = performance.now();
      const res = await fetch('/api/transcribe', {method:'POST', headers:{'Content-Type':type,'X-Audio-Language':'el'},
        body:audio, signal:request.signal});
      if (!res.ok) throw new Error();
      const {text} = await res.json();
      const recognized = performance.now();
      if (request.signal.aborted || activeScope() !== scope || focused !== document.activeElement) return;
      recording = null;
      report('Ακούστηκε «' + clean(text).slice(0, 100) + '».');
      execute(text, origin, scope);
      const finished = performance.now();
      console.info('[owlboard] Χρόνοι φωνητικής εντολής (ms)', {
        microphone: Math.round(captureStart - started), recording: Math.round(captureEnd - captureStart),
        transcription: Math.round(recognized - sent), dispatch: Math.round(finished - recognized),
        total: Math.round(finished - started),
      });
    } catch (error) {
      if (!request.signal.aborted) report(error.name === 'NotAllowedError' ? 'Δεν δόθηκε άδεια μικροφώνου.' : 'Η φωνητική εντολή απέτυχε. Δοκίμασε ξανά.');
    } finally {
      release();
      if (recording === request) recording = null;
    }
  }

  function synchronize() {
    trigger.hidden = !readingPreferences.voiceControl;
    if (!readingPreferences.voiceControl) cancelCommand();
    if (readingPreferences.speakFocus) window.speechSynthesis?.getVoices();
    else silence();
  }
  trigger.onclick = command;
  window.addEventListener('noima-test-focus', () => {
    if (!readingPreferences.speakFocus || recording || readerAudioActive) return;
    silence();
    speak('Η ελληνική εκφώνηση είναι ενεργή.');
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && recording) {
      event.preventDefault();
      cancelCommand();
      report('Η εντολή ακυρώθηκε.');
    } else if (readingPreferences.voiceControl && event.altKey && event.shiftKey && !event.ctrlKey && !event.metaKey && event.code === 'KeyK') {
      event.preventDefault();
      if (!event.repeat) command();
    }
    tabNavigation = event.key === 'Tab';
  }, true);
  document.addEventListener('pointerdown', () => { tabNavigation = false; }, true);
  document.addEventListener('focusin', event => {
    if (recording) cancelCommand();
    if (event.target !== trigger) previousFocus = event.target;
    silence();
    if (tabNavigation) announce(event.target);
    tabNavigation = false;
  });
  window.addEventListener('noima-reader-audio', event => {
    readerAudioActive = event.detail;
    if (readerAudioActive) silence();
  });
  function reset() { cancelCommand(); silence(); }
  window.addEventListener('hashchange', reset);
  window.addEventListener('pagehide', reset);
  document.addEventListener('visibilitychange', () => { if (document.hidden) reset(); });
  window.addEventListener('noima-preferences', synchronize);
  synchronize();
}
