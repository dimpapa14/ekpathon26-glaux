import { mountCamera } from "./camera.js";
import { api, esc, icon, modal, notify, dateLabel } from "./ui.js";
import { mountReader } from "./reader.js";
import { openUpload, openCourse } from "./upload.js";
import { openAccessibilityMenu } from "./access-menu.js";

import { installVoiceNavigation } from "./voice-navigation.js";

const main = document.querySelector("main");
const account = document.querySelector("#account");
const access = document.querySelector("#prefs-button");
const demo = { email: "demo@ekpathon.local", password: "Ekpathon2026!" };
let session = { user: null, configured: false },
  library = { courses: [], notes: [] },
  cleanup = null,
  activeHash = "",
  renderId = 0;
let libraryReturn = null;
let newPhotoId = null;
let filter = "all",
  keyword = "";
const samples = [
  {
    filename: "pendulum.jpg",
    transcription: "Απλό εκκρεμές\nΜικρές ταλαντώσεις\nT = 2π √(ℓ/g)\nΕτικέτες σχήματος: θ, ℓ, m.",
    explanation: "Για μικρές γωνίες θ, η περίοδος Τ μιας πλήρους ταλάντωσης είναι δύο πι επί την τετραγωνική ρίζα του μήκους ℓ προς την επιτάχυνση της βαρύτητας g. Με μακρύτερο νήμα η ταλάντωση διαρκεί περισσότερο. Η μάζα m που φαίνεται στο σχήμα δεν εμφανίζεται στον τύπο.",
    diagram: "Στα δεξιά του πίνακα, ένα νήμα κρέμεται από σταθερό σημείο στήριξης. Μια διακεκομμένη κατακόρυφη γραμμή δείχνει τη θέση ισορροπίας. Το νήμα αποκλίνει προς τα δεξιά και σχηματίζει γωνία θ με την κατακόρυφο. Το ℓ δηλώνει το μήκος του νήματος και το m τη μάζα στο κάτω άκρο του.",
    simple_text: "Ένα βάρος κρέμεται από ένα νήμα.\nΑν το τραβήξεις λίγο στο πλάι και το αφήσεις, το βάρος κινείται πέρα δώθε.\nΟ χρόνος που χρειάζεται για να γυρίσει εκεί που ξεκίνησε λέγεται περίοδος.\nΌταν το νήμα είναι πιο μακρύ, αυτή η κίνηση διαρκεί περισσότερο.",
    image: "pendulum",
    subject: "Φυσική",
    unit: "Ταλαντώσεις",
    title: "Το απλό εκκρεμές",
    kind: "Φωτογραφία πίνακα",
    icon: "board",
  },
  {
    filename: "derivative.jpg",
    transcription: "Παράγωγος συνάρτησης\nf(x) = x²\nf′(x) = 2x\nf′(1) = 2\nΆξονες: x, y.",
    explanation: "Η κλίση της εφαπτομένης δίνεται από την παράγωγο. Για τη συνάρτηση f του x ίσον x στο τετράγωνο, η παράγωγος είναι 2x. Στο x ίσον 1 η τιμή της είναι 2. Αυτή είναι η κλίση της ευθείας στο σημείο επαφής.",
    diagram: "Στο κάτω μέρος της σελίδας ο οριζόντιος άξονας x δείχνει προς τα δεξιά και ο κατακόρυφος άξονας y προς τα πάνω. Μια παραβολή ανοίγει προς τα πάνω με κορυφή στην αρχή των αξόνων. Μια ανερχόμενη ευθεία εφάπτεται στο σημειωμένο σημείο του δεξιού κλάδου.",
    simple_text: "Η καμπύλη στο σχήμα δείχνει τη συνάρτηση f(x) = x².\nΗ παράγωγος μας λέει πόσο απότομα ανεβαίνει ή κατεβαίνει η καμπύλη σε ένα σημείο.\nΓια αυτή τη συνάρτηση, η παράγωγος είναι 2x.\nΌταν το x είναι 1, η παράγωγος είναι 2.\nΗ ευθεία στο σχήμα δείχνει αυτή την κλίση.",
    image: "derivative",
    subject: "Μαθηματικά",
    unit: "Διαφορικός λογισμός",
    title: "Η παράγωγος συνάρτησης",
    kind: "Χειρόγραφες σημειώσεις",
    icon: "pen",
  },
];
access.innerHTML = icon("sliders", 18) + "<span>Προσβασιμότητα</span>";
access.setAttribute("aria-label", "Προσβασιμότητα");
access.onclick = openAccessibilityMenu;
installVoiceNavigation(() => Boolean(session.user && session.greekSpeech));
function canLeave() {
  return (
    !cleanup?.canLeave ||
    cleanup.canLeave() ||
    confirm(
      "Υπάρχουν αλλαγές ή εργασία σε εξέλιξη. Θέλεις να φύγεις από τη σημείωση;",
    )
  );
}
function navigate(hash) {
  hash = hash.replace(/^#/, "");
  if (location.hash === "#" + hash) route();
  else location.hash = hash;
}
function header() {
  account.innerHTML = session.user
    ? `<button class="account-button" aria-haspopup="dialog" aria-label="${esc(session.user.name)}, λογαριασμός και αποσύνδεση"><span class="avatar">${esc(session.user.name.slice(0, 1))}</span><span class="name">${esc(session.user.name)}</span></button>`
    : "";
  if (session.user)
    account.firstElementChild.onclick = () =>
      modal(
        "Λογαριασμός",
        `<p class="account-email">${esc(session.user.email)}</p><button class="btn outline" data-logout>${icon("logout")} Αποσύνδεση</button>`,
        (d) => {
          d.querySelector("[data-logout]").onclick = async () => {
            if (!canLeave()) return;
            try {
              session = await api("/api/logout", { method: "POST", body: {} });
              cleanup?.();
              cleanup = null;
              library = { courses: [], notes: [] };
              libraryReturn = null;
              keyword = "";
              filter = "all";
              d.close();
              history.replaceState(null, "", "#login");
              route();
            } catch (e) {
              notify(e.message);
            }
          };
        },
      );
}
function sampleCards() {
  return samples
    .map(
      (s, i) =>
        `<div><button class="sample-card" data-sample="${i}" aria-labelledby="sample-title-${i}" aria-describedby="sample-subject-${i} sample-kind-${i} sample-demo-help"><img class="sample-photo" src="/assets/${s.image}-thumb.jpg" alt=""><span class="sample-copy"><span class="subject" id="sample-subject-${i}">${esc(s.subject)}</span><strong id="sample-title-${i}">${esc(s.title)}</strong><span class="sample-type" id="sample-kind-${i}">${icon(s.icon, 16)} ${esc(s.kind)}</span></span><span class="go">${icon("chevron-right", 15)}</span></button><audio controls preload="none" aria-label="Ακρόαση δείγματος: ${esc(s.title)}" src="/assets/sample-audio/${s.filename.split(".")[0]}.wav"></audio></div>`,
    )
    .join("");
}
function loginView() {
  const cameraLogin = location.hash === "#camera";
  main.innerHTML = `${cameraLogin ? "" : `<section class="intro-spread">
    <div class="intro-copy"><h1>Ο πίνακας,<br>με τον δικό σου <em>τρόπο.</em></h1>
      <p>Φωτογράφισε το μάθημα. Διάβασε τα γράμματα του πίνακα, άκουσε την εξήγηση και δοκίμασε όσα έμαθες με ένα κουίζ.</p>
      <div class="intro-actions"><button type="button" class="btn primary" data-open-example>${icon("book",18)} Μελέτη παραδείγματος</button>
      <button type="button" class="text-button" data-go-login>Σύνδεση</button></div>
    </div>
    <figure class="lesson-demo"><figcaption><strong>Το απλό εκκρεμές</strong><span>Φυσική</span></figcaption>
      <img src="/assets/pendulum-thumb.jpg" alt="Πίνακας με τον τύπο της περιόδου και ένα βάρος που κρέμεται από νήμα.">
      <div class="demo-reading"><div class="demo-controls" role="group" aria-label="Τρόπος ανάγνωσης παραδείγματος">
      <button type="button" data-demo-view="text" aria-pressed="true">Μεταγραφή</button>
      <button type="button" data-demo-view="simple" aria-pressed="false">Με απλά λόγια</button>
      <button type="button" data-demo-view="audio" aria-pressed="false">Ακρόαση</button></div>
      <div data-demo-content aria-live="polite">Μικρές ταλαντώσεις <strong>T = 2π √(ℓ/g)</strong></div>
      <audio hidden controls preload="none" aria-label="Ακρόαση εξήγησης εκκρεμούς" src="/assets/sample-audio/pendulum.wav"></audio>
      </div></figure></section>`}
    <div class="entry-layout"><section class="login-panel">${cameraLogin ? "<h1>Σύνδεση στην κάμερα</h1>" : "<h2>Σύνδεση</h2>"}
    <p>${cameraLogin ? "Χρησιμοποίησε τον ίδιο λογαριασμό με το laptop." : "Άνοιξε την προσωπική σου βιβλιοθήκη."}</p>
    <form id="login-form" class="fields"><label for="email">Email</label><div class="input-shell">${icon("mail", 18)}<input id="email" name="email" type="email" autocomplete="username" placeholder="onoma@example.gr" required maxlength="254"></div>
    <label for="password">Κωδικός πρόσβασης</label><div class="input-shell">${icon("lock", 18)}<input id="password" name="password" type="password" autocomplete="current-password" placeholder="Κωδικός πρόσβασης" required><button type="button" class="reveal" aria-label="Εμφάνιση κωδικού" aria-pressed="false">${icon("eye", 18)}</button></div>
    <p class="error" id="login-error" role="alert"></p><button class="btn primary" type="submit">Σύνδεση</button></form>
    <button class="btn demo-entry" data-demo>Είσοδος με λογαριασμό demo</button>
    </section>
    <section class="sample-section"><div class="section-head"><div><h2>Έτοιμα παραδείγματα</h2><p>Άκουσε την έτοιμη εξήγηση εδώ ή άνοιξε τη σημείωση με τον λογαριασμό demo.</p></div><span class="sample-count">2 σημειώσεις</span></div><span hidden id="sample-demo-help">Άνοιγμα με τον λογαριασμό demo.</span><div class="sample-grid">${sampleCards()}</div></section></div>`;
  main.querySelector("[data-go-login]")?.addEventListener("click", () => main.querySelector("#email").focus());
  for (const button of main.querySelectorAll("[data-demo-view]")) {
    button.onclick = () => {
      for (const item of main.querySelectorAll("[data-demo-view]")) item.setAttribute("aria-pressed", String(item === button));
      const mode = button.dataset.demoView;
      const content = main.querySelector("[data-demo-content]");
      const audio = main.querySelector(".lesson-demo audio");
      audio.hidden = mode !== "audio";
      if (audio.hidden) audio.pause();
      content.hidden = mode === "audio";
      if (mode === "simple") content.textContent = samples[0].simple_text;
      if (mode === "text") content.innerHTML = "Μικρές ταλαντώσεις <strong>T = 2π √(ℓ/g)</strong>";
    };
  }
  const form = main.querySelector("form"),
    error = main.querySelector("#login-error");
  const password = form.elements.password;
  form.querySelector(".reveal").onclick = (e) => {
    const visible = password.type === "password";
    password.type = visible ? "text" : "password";
    const b = e.currentTarget;
    b.setAttribute(
      "aria-label",
      visible ? "Απόκρυψη κωδικού" : "Εμφάνιση κωδικού",
    );
    b.setAttribute("aria-pressed", String(visible));
    b.innerHTML = icon(visible ? "eye-off" : "eye", 18);
  };
  let busy = false;
  async function login(credentials, sample) {
    if (busy) return;
    busy = true;
    error.textContent = "";
    form.setAttribute("aria-busy", "true");
    main.querySelectorAll("button").forEach((b) => (b.disabled = true));
    try {
      session = await api("/api/login", { method: "POST", body: credentials });
      let target = location.hash === "#camera" ? "camera" : "library";
      if (sample) {
        library = await api("/api/library");
        const row = library.notes.find(
          (n) => n.sample && n.filename === sample.filename,
        );
        target = row ? "note/" + row.id : "example/" + sample.image;
      } else if (/^#note\/\d+$/.test(location.hash))
        target = location.hash.slice(1);
      navigate(target);
    } catch (e) {
      error.textContent = e.message;
      error.scrollIntoView({ block: "nearest" });
    } finally {
      busy = false;
      form.removeAttribute("aria-busy");
      main.querySelectorAll("button").forEach((b) => (b.disabled = false));
    }
  }
  form.onsubmit = (e) => {
    e.preventDefault();
    login({ email: form.elements.email.value, password: password.value });
  };
  main.querySelector("[data-demo]").onclick = () => login(demo);
  main.querySelector("[data-open-example]")?.addEventListener("click", () => login(demo, samples[0]));
  main
    .querySelectorAll("[data-sample]")
    .forEach((b) => (b.onclick = () => login(demo, samples[b.dataset.sample])));
}
function courseName(id) {
  return library.courses.find((c) => c.id === id)?.name || "";
}
function searchText(value) {
  return value.toLocaleLowerCase("el").normalize("NFD").replace(/\p{M}/gu, "").replace(/ς/g, "σ");
}
function drawNotes() {
  const query = searchText(keyword.trim());
  const notes = library.notes.filter(
    (n) =>
      (filter === "all" || String(n.course_id) === filter) &&
      [n.title, n.unit, courseName(n.course_id)].some((v) =>
        searchText(v).includes(query),
      ),
  );
  main.querySelector("[data-count]").textContent =
    notes.length === 1 ? "1 σημείωση" : notes.length + " σημειώσεις";
  main.querySelector(".notes-grid").innerHTML = notes.length
    ? notes
        .map(
          (n) =>
            `<a class="note-tile" href="#note/${n.id}"><div class="tile-photo"><img src="/api/notes/${n.id}/preview?page=${n.page || 1}" loading="lazy" alt=""><span class="tile-type">${icon(n.kind === "pdf" ? "file" : "image", 15)} ${n.kind === "pdf" ? "PDF" : "Εικόνα"}</span></div><div class="tile-copy"><span class="subject">${esc(courseName(n.course_id))}</span><h3>${esc(n.title)}</h3>${n.unit ? `<p>${esc(n.unit)}</p>` : ""}<div class="tile-foot"><span>${icon("calendar", 15)} ${esc(dateLabel(n.date))}</span>${n.sample ? '<span class="sample-stamp">Έτοιμο δείγμα</span>' : ""}</div></div></a>`,
        )
        .join("")
    : `<div class="empty"><span class="login-icon">${icon("book")}</span><h3>${keyword ? "Δεν βρέθηκαν σημειώσεις" : "Καμία σημείωση ακόμη"}</h3><p>${keyword ? "Δοκίμασε άλλο τίτλο, μάθημα ή ενότητα." : "Πρόσθεσε μια εικόνα ή ένα PDF στο μάθημά σου."}</p></div>`;
}
function libraryView() {
  if (!library.courses.some((c) => String(c.id) === filter)) filter = "all";
  main.innerHTML = `<header class="library-heading"><h1>Η βιβλιοθήκη σου</h1><button class="btn primary" data-new-note>${icon("plus", 19)} Νέα σημείωση</button></header>
  <div class="library-workspace"><section class="library-section course-index"><div class="section-head"><h2>Τα μαθήματά μου</h2><button class="text-button" data-new-course>${icon("plus", 18)} Νέο μάθημα</button></div><div class="course-strip" role="group" aria-label="Φίλτρο μαθήματος"></div><button type="button" class="text-button" data-delete-course hidden>Διαγραφή μαθήματος</button></section>
  <section class="library-section notes-section"><div class="section-head"><div class="count-heading"><h2>Σημειώσεις</h2><span data-count class="count" role="status" aria-atomic="true"></span></div><label class="input-shell search">${icon("search", 18)}<input type="search" aria-label="Αναζήτηση σημειώσεων" placeholder="Αναζήτηση σημειώσεων" value="${esc(keyword)}"></label></div><div class="notes-grid"></div></section></div>`;
  const strip = main.querySelector(".course-strip");
  const deleteCourse = main.querySelector("[data-delete-course]");
  deleteCourse.hidden = filter === "all";
  deleteCourse.onclick = async () => {
    const course = library.courses.find(c => String(c.id) === filter);
    if (!course) return;
    const noteCount = library.notes.filter(n => n.course_id === course.id).length;
    const contents = noteCount === 1 ? "η μία σημείωσή του" : `οι ${noteCount} σημειώσεις του`;
    const message = noteCount
      ? `Να διαγραφούν οριστικά το μάθημα «${course.name}» και ${contents};`
      : `Να διαγραφεί οριστικά το κενό μάθημα «${course.name}»;`;
    if (!window.confirm(message)) return;
    deleteCourse.disabled = true;
    try {
      await api(`/api/courses/${course.id}`, { method: "DELETE", body: {noteCount} });
      filter = "all";
      keyword = "";
      await route();
      notify("Το μάθημα διαγράφηκε.");
    } catch (error) {
      deleteCourse.disabled = false;
      notify(error.message);
    }
  };
  function courses() {
    strip.innerHTML = [
      { id: "all", name: "Όλα τα μαθήματα" },
      ...library.courses,
    ]
      .map(
        (c) =>
          `<button type="button" data-filter="${esc(c.id)}" class="course" aria-pressed="${String(c.id) === filter}">${icon(c.id === "all" ? "layers" : c.name === "Φυσική" ? "atom" : c.name === "Μαθηματικά" ? "math" : "book", 20)} <span>${esc(c.name)}</span><span class="course-selected" aria-hidden="true">${icon("check", 18)}</span></button>`,
      )
      .join("");
    strip.querySelectorAll("button").forEach(
      (b) =>
        (b.onclick = () => {
          filter = b.dataset.filter;
          deleteCourse.hidden = filter === "all";
          for (const btn of strip.children)
            btn.setAttribute("aria-pressed", String(btn === b));
          drawNotes();
        }),
    );
  }
  courses();
  drawNotes();
  main.querySelector("input[type=search]").oninput = (e) => {
    keyword = e.target.value;
    drawNotes();
  };
  main.querySelector("[data-new-course]").onclick = () =>
    openCourse(async (c) => {
      filter = String(c.id);
      keyword = "";
      await route();
    });
  main.querySelector("[data-new-note]").onclick = () =>
    openUpload(library.courses, filter, note => {
      newPhotoId = note.kind === "image" && session.configured ? note.id : null;
      navigate("note/" + note.id);
    }, session.aiProvider, session.cameraUrl);
}
async function route() {
  if (!canLeave()) {
    history.replaceState(null, "", activeHash || "#library");
    return;
  }
  const openingNote = /^#note\/\d+$/.test(location.hash);
  if (openingNote && main.querySelector(".notes-grid")) {
    const tile = main.querySelector(`.note-tile[href="${location.hash}"]`);
    libraryReturn = tile ? { hash: location.hash, top: tile.getBoundingClientRect().top } : null;
  }
  const previousHash = activeHash;
  cleanup?.();
  cleanup = null;
  const ticket = ++renderId;
  activeHash = location.hash;
  header();
  main.setAttribute("aria-busy", "true");
  try {
    if (!session.user) {
      document.title = "Σύνδεση · owlboard";
      loginView();
    } else if (samples.some(sample => location.hash === "#example/" + sample.image)) {
      const sample = samples.find(item => location.hash === "#example/" + item.image);
      document.title = sample.title + " · owlboard";
      main.innerHTML = `<article class="note-reader"><a class="reader-back" href="#library">Βιβλιοθήκη</a>
        <header class="reader-heading"><div><p class="reader-context">${esc(sample.subject)}</p><h1>${esc(sample.title)}</h1></div></header>
        <div class="reader-layout"><div class="reader-main">
        ${[["Μεταγραφή", sample.transcription], ["Περιγραφή διαγράμματος", sample.diagram], ["Με απλά λόγια", sample.simple_text], ["Επεξήγηση", sample.explanation]].map(([label, text]) =>
          `<section class="reader-card reader-section"><h2>${label}</h2><p class="example-reading">${esc(text)}</p></section>`).join("")}
        </div><aside class="reader-card"><h2>Αρχικό υλικό</h2><img class="example-board" src="/assets/${sample.image}-thumb.jpg" alt="">
        <audio controls preload="none" aria-label="Ακρόαση εξήγησης" src="/assets/sample-audio/${sample.image}.wav"></audio></aside></div></article>`;
    } else if (location.hash === "#camera") {
      document.title = "Κάμερα πίνακα · owlboard";
      cleanup = mountCamera(main);
    } else {
      library = await api("/api/library");
      if (ticket !== renderId) return;
      const match = /^#note\/(\d+)$/.exec(location.hash);
      if (match) {
        const note = library.notes.find((n) => String(n.id) === match[1]);
        document.title = (note?.title || "Σημείωση") + " · owlboard";
        const analyzeUpload = newPhotoId === Number(match[1]);
        newPhotoId = null;
        const next = await mountReader(main, match[1], {
          api,
          icon,
          esc,
          navigate,
          analyzeUpload,
          session,
          library,
          notify,
        });
        if (ticket !== renderId) {
          next?.();
          return;
        }
        cleanup = next;
      } else {
        document.title = "Βιβλιοθήκη · owlboard";
        libraryView();
      }
    }
    if (ticket > 1) {
      const returning = session.user && !openingNote && libraryReturn?.hash === previousHash;
      const tile = returning && main.querySelector(`.note-tile[href="${previousHash}"]`);
      if (tile) {
        tile.focus({ preventScroll: true });
        window.scrollBy(0, tile.getBoundingClientRect().top - libraryReturn.top);
        tile.scrollIntoView({ block: "nearest" });
      } else {
        main.focus({ preventScroll: true });
        window.scrollTo(0, 0);
      }
      if (!openingNote) libraryReturn = null;
    }
  } catch (e) {
    if (ticket !== renderId) return;
    if (e.status === 401) {
      session.user = null;
      header();
      loginView();
    } else {
      main.innerHTML = `<h1>Αδυναμία φόρτωσης</h1><p role="alert">${esc(e.message)}</p><button class="btn outline">Επανάληψη</button>`;
      main.querySelector("button").onclick = route;
    }
  } finally {
    if (ticket === renderId) main.removeAttribute("aria-busy");
  }
}
document.querySelector(".skip-link").onclick = (e) => {
  e.preventDefault();
  main.focus();
};
const scrollTopButton = document.querySelector("#scroll-top");
function updateScrollTopButton() {
  scrollTopButton.hidden = window.scrollY < Math.min(400, window.innerHeight / 2);
}
window.addEventListener("scroll", updateScrollTopButton, { passive: true });
window.addEventListener("resize", updateScrollTopButton);
updateScrollTopButton();
scrollTopButton.onclick = () => {
  main.focus({ preventScroll: true });
  window.scrollTo({ top: 0, behavior: "instant" });
};
window.addEventListener("hashchange", route);
window.addEventListener("pageshow", (e) => {
  if (e.persisted) location.reload();
});
async function start() {
  try {
    session = await api("/api/session");
    await route();
  } catch {
    main.innerHTML =
      '<h1>Ο server δεν απαντά</h1><button class="btn outline">Επανάληψη</button>';
    main.removeAttribute("aria-busy");
    main.querySelector("button").onclick = start;
  }
}
if (location.pathname === "/camera" && !location.hash) history.replaceState(null, "", "/camera#camera");
start();
