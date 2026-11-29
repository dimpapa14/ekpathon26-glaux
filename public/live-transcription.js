const maxTranscriptLength = 12000;

export function microphoneUnavailable(configured) {
  if (!window.isSecureContext) return 'Για πρόσβαση στο μικρόφωνο, άνοιξε το owlboard μέσω HTTPS ή από τη διεύθυνση localhost στο laptop.';
  if (!configured) return 'Η υπηρεσία φωνής OpenAI δεν έχει ρυθμιστεί στον server.';
  if (!navigator.mediaDevices?.getUserMedia) return 'Ο browser δεν παρέχει πρόσβαση στο μικρόφωνο.';
  return '';
}

function limitTranscript(text) {
  let excess = text.textContent.length - maxTranscriptLength;
  while (excess > 0) {
    const first = text.firstElementChild;
    const length = first.textContent.length;
    if (length > excess) {
      first.textContent = first.textContent.slice(excess);
      break;
    }
    first.remove();
    excess -= length;
  }
}

export function mountLiveTranscription(panel, api, configured, noteEndpoint) {
  const button = panel.querySelector('#live-toggle');
  const status = panel.querySelector('#live-status');
  const text = panel.querySelector('#live-text');
  const announcement = panel.querySelector('#live-final');
  const save = panel.querySelector('#live-save');
  const saveStatus = panel.querySelector('#live-save-status');
  const archive = panel.querySelector('#live-saved');
  const archiveBody = archive.querySelector('div');
  const pendingBatches = [];
  let saving = false;
  let archiveRequest = 0;

  async function showArchive() {
    const request = ++archiveRequest;
    try {
      const {entries} = await api(noteEndpoint + '/live-text');
      if (request !== archiveRequest || !panel.isConnected) return;
      archiveBody.replaceChildren();
      for (const entry of entries) {
        const paragraph = document.createElement('p');
        paragraph.textContent = entry.text;
        archiveBody.append(paragraph);
      }
      if (!entries.length) archiveBody.textContent = 'Δεν έχεις αποθηκεύσει ζωντανή μεταγραφή.';
    } catch (error) {
      if (request === archiveRequest) archiveBody.textContent = error.message;
    }
  }

  archive.ontoggle = () => { if (archive.open) showArchive(); };
  save.onclick = async () => {
    if (saving || current || !pendingBatches.length) return;
    saving = true;
    save.disabled = button.disabled = true;
    saveStatus.textContent = 'Αποθήκευση μεταγραφής…';
    try {
      while (pendingBatches.length) {
        await api(noteEndpoint + '/live-text', {method: 'POST', body: pendingBatches[0]});
        pendingBatches.shift();
      }
      save.hidden = true;
      saveStatus.textContent = 'Η ζωντανή μεταγραφή αποθηκεύτηκε στη σημείωση.';
      if (archive.open) await showArchive();
    } catch (error) {
      saveStatus.textContent = error.message + ' Μπορείς να επαναλάβεις την αποθήκευση.';
    } finally {
      saving = false;
      save.disabled = button.disabled = false;
    }
  };
  let current = null;

  function close(message) {
    const session = current;
    current = null;
    if (session) {
      clearTimeout(session.deadline);
      clearInterval(session.interval);
      session.controller.abort();
      session.stream?.getTracks().forEach(track => track.stop());
      session.pc?.close();
      const transcript = [...session.transcript.values()].join('\n').trim();
      // Keep retry IDs stable even if a reply is lost after the server commits.
      for (const part of transcript.match(/[\s\S]{1,200000}/gu) || []) {
        if (part.trim()) pendingBatches.push({batch_id: crypto.randomUUID(), text: part});
      }
      save.hidden = !pendingBatches.length;
    }
    button.textContent = 'Έναρξη μεταγραφής';
    button.disabled = false;
    status.textContent = message;
  }

  function receive(session, event) {
    if (current !== session) return;
    const data = JSON.parse(event.data);
    if (data.type === 'error' || data.type === 'conversation.item.input_audio_transcription.failed') {
      close('Η μεταγραφή διακόπηκε. Μπορείς να ξεκινήσεις ξανά.');
      return;
    }
    const final = data.type === 'conversation.item.input_audio_transcription.completed';
    const committed = data.type === 'input_audio_buffer.committed';
    if (!final && !committed && data.type !== 'conversation.item.input_audio_transcription.delta') return;
    const follow = text.scrollHeight - text.clientHeight - text.scrollTop < 64;
    let line = session.lines.get(data.item_id);
    if (!line) {
      line = document.createElement('p');
      session.lines.set(data.item_id, line);
      text.append(line);
      session.transcript.set(data.item_id, '');
    }
    if (committed) return;
    session.transcript.set(data.item_id, final ? data.transcript : session.transcript.get(data.item_id) + data.delta);
    line.textContent = final ? data.transcript : line.textContent + data.delta;
    limitTranscript(text);
    if (line.textContent) text.hidden = false;
    if (follow) text.scrollTop = text.scrollHeight;
    if (final) {
      announcement.textContent = data.transcript;
      session.lines.delete(data.item_id);
      session.outstanding--;
      if (session.stopping && session.outstanding === 0) close('Η μεταγραφή σταμάτησε.');
    }
  }

  function commit(session) {
    session.channel.send(JSON.stringify({type: 'input_audio_buffer.commit'}));
    session.outstanding++;
    session.lastCommit = performance.now();
  }

  async function start() {
    const session = {controller: new AbortController(), lines: new Map(), transcript: new Map(), outstanding: 0};
    current = session;
    save.hidden = true;
    saveStatus.textContent = '';
    button.textContent = 'Ακύρωση σύνδεσης';
    status.textContent = 'Αναμονή για το μικρόφωνο…';
    try {
      const stream = await navigator.mediaDevices.getUserMedia({audio: true});
      if (current !== session) {
        stream.getTracks().forEach(track => track.stop());
        return;
      }
      session.stream = stream;
      const pc = session.pc = new RTCPeerConnection();
      for (const track of stream.getAudioTracks()) {
        track.enabled = false;
        track.onended = () => { if (current === session) close('Το μικρόφωνο αποσυνδέθηκε.'); };
        pc.addTrack(track, stream);
      }
      status.textContent = 'Σύνδεση με την OpenAI…';
      session.deadline = setTimeout(() => {
        if (current === session) close('Η σύνδεση άργησε. Δοκίμασε ξανά.');
      }, 25000);
      const channel = session.channel = pc.createDataChannel('oai-events');
      const disconnected = () => {
        if (current === session) close('Η σύνδεση διακόπηκε. Μπορείς να ξεκινήσεις ξανά.');
      };
      channel.onclose = channel.onerror = disconnected;
      pc.onconnectionstatechange = () => { if (pc.connectionState === 'failed') disconnected(); };
      channel.onmessage = event => receive(session, event);
      channel.onopen = () => {
        if (current !== session) return;
        clearTimeout(session.deadline);
        stream.getAudioTracks().forEach(track => { track.enabled = true; });
        session.lastCommit = performance.now();
        session.interval = setInterval(() => commit(session), 20000);
        status.textContent = 'Το μικρόφωνο είναι ενεργό.';
        button.textContent = 'Διακοπή μεταγραφής';
      };
      await pc.setLocalDescription(await pc.createOffer());
      if (current !== session) return;
      const reply = await api('/api/live-transcription', {
        method: 'POST', body: {sdp: pc.localDescription.sdp}, signal: session.controller.signal,
      });
      if (current === session) await pc.setRemoteDescription({type: 'answer', sdp: reply.sdp});
    } catch (error) {
      if (current === session) close(error.name === 'NotAllowedError'
        ? 'Χρειάζεται άδεια χρήσης του μικροφώνου.'
        : 'Η ζωντανή μεταγραφή δεν ξεκίνησε. Έλεγξε το μικρόφωνο και τη σύνδεση.');
    }
  }

  function stop() {
    const session = current;
    if (!session || session.channel?.readyState !== 'open') {
      close('Η σύνδεση ακυρώθηκε.');
      return;
    }
    session.stopping = true;
    clearInterval(session.interval);
    session.stream.getTracks().forEach(track => track.stop());
    if (performance.now() - session.lastCommit > 150) commit(session);
    if (!session.outstanding) return close('Η μεταγραφή σταμάτησε.');
    button.disabled = true;
    status.textContent = 'Ολοκληρώνεται η τελευταία φράση…';
    session.deadline = setTimeout(() => {
      if (current === session) close('Η μεταγραφή σταμάτησε. Η τελευταία φράση μπορεί να είναι ημιτελής.');
    }, 8000);
  }

  const unavailable = microphoneUnavailable(configured) ||
    (!window.RTCPeerConnection ? 'Ο browser δεν υποστηρίζει WebRTC για ζωντανή μεταγραφή.' : '');
  button.disabled = Boolean(unavailable);
  if (unavailable) status.textContent = unavailable;
  button.onclick = () => { if (current) stop(); else start(); };
  panel.ontoggle = () => { if (!panel.open && current && !current.stopping) stop(); };
  const leave = () => { if (current) close('Η μεταγραφή σταμάτησε.'); };
  window.addEventListener('pagehide', leave);
  return () => {
    window.removeEventListener('pagehide', leave);
    leave();
  };
}
