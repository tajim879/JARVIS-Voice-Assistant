const note = document.getElementById('note'), status = document.getElementById('status');
jarvis.memory.read('note').then(v => { note.value = v || ''; }).catch(e => { status.textContent = 'Cannot load: ' + e.message; });
document.getElementById('save').addEventListener('click', () => {
  jarvis.memory.write('note', note.value).then(() => { status.textContent = 'Saved'; }).catch(e => { status.textContent = 'Not saved: ' + e.message; });
});
