import { connectCamera } from "./camera.js";
import { api, esc, icon, modal, notify } from "./ui.js";

export function openCourse(onSaved) {
  modal(
    "Νέο μάθημα",
    `<form class="fields"><label for="course-name">Όνομα μαθήματος</label><input id="course-name" name="name" required maxlength="200" placeholder="π.χ. Ηλεκτρομαγνητισμός" autofocus><p class="error" role="alert"></p><button class="btn primary" type="submit">${icon("plus", 18)} Δημιουργία μαθήματος</button></form>`,
    (d) => {
      const f = d.querySelector("form");
      f.onsubmit = async (e) => {
        e.preventDefault();
        const button = f.querySelector("button");
        button.disabled = true;
        try {
          const c = await api("/api/courses", {
            method: "POST",
            body: { name: f.elements.name.value },
          });
          d.close();
          notify("Το μάθημα δημιουργήθηκε.");
          await onSaved(c);
        } catch (error) {
          f.querySelector("[role=alert]").textContent = error.message;
        } finally {
          button.disabled = false;
        }
      };
    },
  );
}
function base64File(file) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result.split(",")[1]);
    r.onerror = () =>
      reject(new Error("Το αρχείο δεν διαβάστηκε. Επίλεξέ το ξανά."));
    r.readAsDataURL(file);
  });
}
export function openUpload(courses, filter, onSaved, provider, cameraUrl, existingNote = null) {
  if (!courses.length) {
    openCourse((c) => openUpload([c], String(c.id), onSaved, provider, cameraUrl));
    return;
  }
  const today = new Date();
  today.setMinutes(today.getMinutes() - today.getTimezoneOffset());
  const acceptFiles = `image/jpeg,image/png,image/webp,.heic,.heif${existingNote ? "" : ",application/pdf"}`;
  modal(
    existingNote ? "Προσθήκη εικόνας" : "Νέα σημείωση",
    `<form class="fields upload-form"><div class="file-area">
  <span class="upload-symbol">${icon("upload", 24)}</span><strong data-filename role="status">Πρόσθεσε το εκπαιδευτικό υλικό</strong>
  <small>JPG, PNG, WebP, HEIC${existingNote ? "" : " ή PDF"} · έως 25 MB</small>
  <div class="file-buttons"><button type="button" class="btn outline" data-choose>${icon("file", 16)} Επιλογή αρχείου</button>
  <button type="button" class="btn outline" data-camera>${icon("camera", 17)} Κάμερα</button>
  <button type="button" class="btn outline" data-receive>Λήψη από κινητό</button>
  <button type="button" class="btn outline unavailable-source" disabled>Λήψη από UniFlix</button>
  <button type="button" class="btn outline unavailable-source" disabled>Λήψη από σταθερή κάμερα</button></div>
  <div data-transfer hidden><p>Στο κινητό άνοιξε <strong data-address></strong> και συνδέσου στον ίδιο λογαριασμό.</p>
  <p role="status"></p><img class="transfer-preview" hidden alt="Φωτογραφία από το κινητό"><button type="button" class="btn outline" data-cancel>Ακύρωση παραλαβής</button></div>
  <input type="file" id="upload-file" accept="${acceptFiles}" hidden><input type="file" id="camera-file" accept="image/*" capture="environment" hidden></div>
  <label for="photo-subject">Τι δείχνει η φωτογραφία;</label>
  <select id="photo-subject" name="photo_subject">
    <option value="auto">Αυτόματος εντοπισμός</option>
    <option value="notebook">Σελίδα τετραδίου</option>
  </select>
  ${existingNote ? `<input name="course_id" type="hidden" value="${existingNote.course_id}"><input name="title" type="hidden"><input name="unit" type="hidden"><input name="date" type="hidden">` : `
  <label for="note-title">Τίτλος σημείωσης</label><input name="title" id="note-title" required maxlength="200" placeholder="π.χ. Μικρές ταλαντώσεις">
  <div class="field-row"><div><label for="course-id">Μάθημα</label><select id="course-id" name="course_id">${courses.map((c) => `<option value="${c.id}" ${String(c.id) === filter ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select></div>
  <div><label for="note-date">Ημερομηνία</label><input id="note-date" name="date" required type="date" value="${today.toISOString().slice(0, 10)}"></div></div>
  <label for="note-unit">Ενότητα <span class="optional">(προαιρετικά)</span></label><input id="note-unit" name="unit" maxlength="200">`}
  ${provider ? `<p>Με την αποθήκευση φωτογραφίας, η εικόνα αποστέλλεται στην υπηρεσία ${esc(provider)} για αυτόματη περικοπή και ανάγνωση του υλικού.</p>` : ''}
  <p class="error" role="alert"></p><p class="upload-status" role="status"></p><button class="btn primary" type="submit">Αποθήκευση και προεπισκόπηση</button></form>`,
    (d) => {
      const f = d.querySelector("form"),
        fileInput = f.querySelector("#upload-file"),
        camera = f.querySelector("#camera-file"),
        error = f.querySelector("[role=alert]"),
        status = f.querySelector(".upload-status"),
        filename = f.querySelector("[data-filename]");
      let file = null,
        oldTitle = "",
        busy = false;
      const cameraTransfer = connectCamera(d, f, cameraUrl, name => {
        file = null;
        filename.textContent = name || "Πρόσθεσε το εκπαιδευτικό υλικό";
        if (name && (!f.elements.title.value || f.elements.title.value === oldTitle)) {
          oldTitle = name.replace(/\.[^.]+$/, "");
          f.elements.title.value = oldTitle;
        }
      });
      function accept(newFile) {
        if (!newFile) return;
        cameraTransfer.cancel();
        if (newFile.size > 25 * 1024 * 1024 || !newFile.size) {
          file = null;
          filename.textContent = "Πρόσθεσε το εκπαιδευτικό υλικό";
          for (const input of [fileInput, camera]) input.value = "";
          error.textContent = "Επίλεξε μη κενό αρχείο έως 25 MB.";
          return;
        }
        file = newFile;
        error.textContent = "";
        filename.textContent = file.name;
        if (!f.elements.title.value || f.elements.title.value === oldTitle) {
          oldTitle = file.name.replace(/\.[^.]+$/, "").slice(0, 200);
          f.elements.title.value = oldTitle;
        }
      }
      f.querySelector("[data-choose]").onclick = () => fileInput.click();
      f.querySelector("[data-camera]").onclick = () => camera.click();
      for (const el of [fileInput, camera])
        el.onchange = () => accept(el.files[0]);
      const area = f.querySelector(".file-area");
      area.ondragover = (e) => {
        e.preventDefault();
        area.classList.add("dragging");
      };
      area.ondragleave = () => area.classList.remove("dragging");
      area.ondrop = (e) => {
        e.preventDefault();
        area.classList.remove("dragging");
        if (!busy) accept(e.dataTransfer.files[0]);
      };
      f.onsubmit = async (e) => {
        e.preventDefault();
        if (busy) return;
        if (!file && !cameraTransfer.photo) {
          error.textContent = "Επίλεξε φωτογραφία ή PDF για τη σημείωση.";
          f.querySelector("[data-choose]").focus();
          return;
        }
        busy = true;
        error.textContent = "";
        status.textContent = /\.pdf$/i.test(file?.name || "") || file?.type === "application/pdf"
          ? "Αποθήκευση αρχείου…" : "Αποθήκευση φωτογραφίας και εντοπισμός υλικού…";
        const payload = {
          course_id: Number(f.elements.course_id.value),
          title: f.elements.title.value.trim(),
          unit: f.elements.unit.value.trim(),
          date: f.elements.date.value,
          filename: file?.name,
          notebook: f.elements.photo_subject.value === "notebook",
        };
        const controls = d.querySelectorAll("input,button,select");
        const disabledBefore = [...controls].map(el => el.disabled);
        controls.forEach((el) => (el.disabled = true));
        const hold = (e) => e.preventDefault();
        d.addEventListener("cancel", hold);
        try {
          if (cameraTransfer.photo) payload.camera_transfer = cameraTransfer.photo.id;
          else payload.data = await base64File(file);
          if (existingNote) payload.version = existingNote.version;
          const url = existingNote ? `/api/notes/${existingNote.id}/images` : "/api/notes";
          const n = await api(url, { method: "POST", body: payload });
          d.close();
          notify(existingNote ? "Η εικόνα προστέθηκε." : "Η σημείωση αποθηκεύτηκε.");
          onSaved(n);
        } catch (err) {
          error.textContent = err.message;
        } finally {
          busy = false;
          controls.forEach((el, index) => (el.disabled = disabledBefore[index]));
          d.removeEventListener("cancel", hold);
          status.textContent = "";
        }
      };
    },
  );
}
