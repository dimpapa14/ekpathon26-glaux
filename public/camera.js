import {api} from "./ui.js";

export function mountCamera(main) {
  main.innerHTML = `<section class="reader-card fields camera-page">
    <h1>Κάμερα πίνακα</h1><p role="status" data-destination></p>
    <div class="file-buttons"><button class="btn outline" data-camera>Τράβηξε φωτογραφία</button>
    <button class="btn outline" data-gallery>Επίλεξε από τη συλλογή</button></div>
    <input hidden data-shot type="file" accept="image/*" capture="environment">
    <input hidden data-file type="file" accept="image/*,.heic,.heif">
    <img class="transfer-preview" alt="Φωτογραφία προς αποστολή" hidden>
    <button class="btn primary" data-send disabled>Αποστολή στο laptop</button>
    <p role="status" data-result></p><a href="#library">Βιβλιοθήκη</a></section>`;
  const get = selector => main.querySelector(selector);
  const image = get("img"), send = get("[data-send]"), result = get("[data-result]");
  let request, selection, objectUrl, busy = false, active = true, timer;
  function reset() {
    selection = null;
    if (objectUrl) URL.revokeObjectURL(objectUrl);
    objectUrl = null;
    image.hidden = true;
    image.removeAttribute("src");
  }
  function controls() {
    const disabled = busy || !request || Boolean(request.filename);
    get("[data-camera]").disabled = get("[data-gallery]").disabled = disabled;
    send.disabled = disabled || !selection;
  }
  async function poll() {
    try {
      const next = await api("/api/camera");
      if (!active) return;
      if (next?.id !== request?.id) {
        reset();
        result.textContent = "";
      }
      request = next;
      const message = !next ? "Στο laptop άνοιξε «Νέα σημείωση» και πάτησε «Λήψη από κινητό»."
        : next.filename ? "Η φωτογραφία παραλήφθηκε στο laptop."
        : "Αποστολή στο μάθημα «" + next.course + "».";
      if (get("[data-destination]").textContent !== message) get("[data-destination]").textContent = message;
      controls();
    } catch (error) {
      if (active) get("[data-destination]").textContent = error.message;
    } finally {
      if (active) timer = setTimeout(poll, 1200);
    }
  }
  for (const [button, input] of [["[data-camera]", "[data-shot]"], ["[data-gallery]", "[data-file]"]]) {
    let chosenRequest;
    get(button).onclick = () => {
      chosenRequest = request?.id;
      get(input).click();
    };
    get(input).onchange = e => {
      const file = e.target.files[0];
      e.target.value = "";
      if (!file) return;
      if (!request || request.filename || (chosenRequest && chosenRequest !== request.id)) {
        result.textContent = "Η παραλαβή άλλαξε. Έλεγξε το μάθημα και επίλεξε ξανά τη φωτογραφία.";
        return;
      }
      reset();
      result.textContent = "";
      if (!file.size || file.size > 25 * 1024 * 1024)
        result.textContent = "Επίλεξε μη κενή φωτογραφία έως 25 MB.";
      else {
        selection = file;
        objectUrl = URL.createObjectURL(file);
        image.src = objectUrl;
        image.hidden = false;
      }
      controls();
    };
  }
  image.onerror = () => {
    if (selection) result.textContent = "Η συσκευή δεν εμφανίζει προεπισκόπηση. Μπορείς να στείλεις τη φωτογραφία.";
  };
  send.onclick = async () => {
    if (send.disabled) return;
    const id = request.id;
    busy = true;
    controls();
    result.textContent = "Αποστολή φωτογραφίας…";
    try {
      const response = await fetch("/api/camera/" + id + "/image", {method: "POST", body: selection});
      if (!response.ok) {
        const answer = await response.json().catch(() => ({}));
        if (active && request?.id === id)
          result.textContent = answer?.error || `Η αποστολή απέτυχε (HTTP ${response.status}).`;
        return;
      }
      if (active && request?.id === id) {
        request.filename = true;
        reset();
        result.textContent = "Η αποστολή ολοκληρώθηκε.";
      }
    } catch {
      if (active && request?.id === id)
        result.textContent = "Η σύνδεση διακόπηκε κατά την αποστολή. Δοκίμασε ξανά.";
    } finally {
      busy = false;
      if (active) controls();
    }
  };
  controls();
  poll();
  return () => { active = false; clearTimeout(timer); reset(); };
}

// A transfer belongs to this open form. A delayed response from a closed form
// may cancel its own transfer, never another form's.
export function connectCamera(dialog, form, cameraUrl, received) {
  const start = form.querySelector("[data-receive]");
  const panel = form.querySelector("[data-transfer]");
  const status = panel.querySelector("[role=status]");
  const preview = panel.querySelector("img");
  panel.querySelector("[data-address]").textContent = cameraUrl || (location.protocol === "https:" ? location.origin + "/camera" : "τη σελίδα /camera του laptop μέσω Tailscale");
  let transfer, timer, generation = 0;
  function cancel() {
    generation++;
    clearTimeout(timer);
    const id = transfer?.id;
    transfer = null;
    panel.hidden = true;
    preview.hidden = true;
    preview.removeAttribute("src");
    start.disabled = false;
    form.elements.course_id.disabled = false;
    if (id) api("/api/camera/" + id, {method:"DELETE"}).catch(() => {});
  }
  start.onclick = async () => {
    cancel();
    const ticket = generation;
    start.disabled = true;
    form.elements.course_id.disabled = true;
    panel.hidden = false;
    status.textContent = "Αναμονή φωτογραφίας…";
    try {
      const row = await api("/api/camera", {method:"POST", body:{course_id:Number(form.elements.course_id.value)}});
      if (generation !== ticket) {
        await api("/api/camera/" + row.id, {method:"DELETE"});
        return;
      }
      transfer = row;
      async function poll() {
        try {
          const next = await api("/api/camera/" + row.id);
          if (generation !== ticket) return;
          if (next.filename) {
            transfer = next;
            preview.src = "/api/camera/" + row.id + "/image";
            preview.hidden = false;
            received(next.filename);
            status.textContent = "Η φωτογραφία παραλήφθηκε.";
            return;
          }
        } catch (error) {
          if (generation !== ticket) return;
          status.textContent = error.message;
          if (error.status === 410 || error.status === 401) {
            transfer = null;
            start.disabled = false;
            form.elements.course_id.disabled = false;
            return;
          }
        }
        timer = setTimeout(poll, 1000);
      }
      poll();
    } catch (error) {
      if (generation === ticket) {
        status.textContent = error.message;
        start.disabled = false;
        form.elements.course_id.disabled = false;
      }
    }
  };
  panel.querySelector("[data-cancel]").onclick = () => { cancel(); received(""); start.focus(); };
  dialog.addEventListener("close", cancel, {once:true});
  return {cancel, get photo() { return transfer?.filename ? transfer : null; }};
}
