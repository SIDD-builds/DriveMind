const el = id => document.getElementById(id)
const create = (tag, text) => {
  const node = document.createElement(tag)
  node.textContent = text
  return node
}
let selected = '', documents = [], mode, requestId = 0
async function api(path, options) {
  const response = await fetch(path, options)
  const data = await response.json()
  if (!response.ok) throw new Error(Array.isArray(data.detail) ? data.detail[0].msg : data.detail)
  return data
}
function reset() {
  requestId++
  el('result').hidden = true
  el('message').textContent = ''
  el('ask').disabled = false
}
function renderFiles() {
  const current = documents.find(d => d.doc_id === selected)
  if (!current) selected = ''
  el('scope').textContent = current?.file_name || 'All documents'
  el('count').textContent = documents.length
  el('meta').textContent = documents.length
    ? documents.reduce((sum, d) => sum + d.chunks, 0) + ' indexed passages'
    : 'Sync to index your first documents.'
  el('files').replaceChildren()
  for (const d of [{doc_id:'', file_name:'All documents'}, ...documents]) {
    const button = create('button', d.file_name)
    const kind = d.file_name.toLowerCase().endsWith('.pdf') ? 'PDF' :
      d.file_name.toLowerCase().endsWith('.txt') ? 'TXT' : 'DOC'
    button.prepend(create('b', d.doc_id ? kind : 'ALL'))
    button.setAttribute('aria-pressed', String(selected === d.doc_id))
    button.onclick = () => { selected = d.doc_id; reset(); renderFiles() }
    el('files').append(button)
  }
}
async function refresh() {
  documents = await api('/documents')
  renderFiles()
}
async function sync(resume=false) {
  el('sync').disabled = true
  reset()
  try {
    el('progress').textContent = 'Checking files…'
    if (!resume) {
      const link = el('folderLink').value.trim()
      if (mode === 'drive' && link) {
        await api('/sync-drive', {method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({folder_url:link})})
        selected = ''
      } else await api('/sync-drive?background=true', {method:'POST'})
    }
    for (;;) {
      const s = await api('/sync-status')
      if (s.status === 'failed') throw new Error(s.error)
      if (s.status !== 'running') {
        el('progress').textContent = [
          s.added+' new · '+s.updated+' updated · '+s.skipped+' unchanged · '+s.removed+' removed',
          ...s.failed.map(f => f.file_name+' — '+f.reason)
        ].join('\n')
        reset()
        await refresh()
        break
      }
      el('progress').textContent = 'Indexing '+s.processed+' of '+s.total+'…'
      await new Promise(resolve => setTimeout(resolve, 800))
    }
  } catch (e) { el('progress').textContent = e.message }
  finally { el('sync').disabled = false }
}
el('sync').onclick = () => sync()
el('q').onkeydown = e => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    if (!el('ask').disabled) el('form').requestSubmit()
  }
}
for (const button of el('examples').children) {
  button.onclick = () => { el('q').value = button.textContent; el('form').requestSubmit() }
}
el('form').onsubmit = async e => {
  e.preventDefault()
  const query = el('q').value.trim()
  if (!query || el('sync').disabled) return
  const id = ++requestId
  el('ask').disabled = true
  el('result').hidden = true
  el('message').textContent = 'Searching documents…'
  try {
    const data = await api('/ask', {method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({query,doc_id:selected || null})})
    if (id !== requestId) return
    el('message').textContent = ''
    el('label').textContent = data.mode === 'demo' ? 'Source excerpt' : 'Answer'
    el('answer').textContent = data.answer
    el('cache').textContent = data.cached ? 'Cached' : ''
    el('citations').replaceChildren()
    for (const c of data.citations) {
      const item = document.createElement('details')
      item.append(create('summary',c.file_name+(c.page ? ' · Page '+c.page : ' · Passage '+(c.position+1))),
        create('p',c.text))
      if (c.source === 'gdrive') {
        const link = create('a','Open in Drive ↗')
        link.href = 'https://drive.google.com/open?id='+encodeURIComponent(c.doc_id)
        link.target = '_blank'
        link.rel = 'noopener noreferrer'
        item.append(link)
      }
      el('citations').append(item)
    }
    el('result').hidden = false
  } catch (err) { if (id === requestId) el('message').textContent = err.message }
  finally { if (id === requestId) el('ask').disabled = false }
}
async function init() {
  await refresh()
  const health = await api('/health')
  mode = health.mode
  if (mode === 'drive') {
    el('folderLabel').hidden = false
    if (health.folder_id) el('folderLink').value = 'https://drive.google.com/drive/folders/'+health.folder_id
    const examples = el('examples').children
    examples[1].textContent = 'What are our company policies on compliance?'
    examples[2].textContent = 'How many earned leaves does an intern get?'
  }
  el('mode').textContent = {demo:'Offline demo',samples:'Samples · Ollama',drive:'Drive · Ollama'}[mode]
  el('syncText').textContent = mode === 'drive' ? 'Sync Google Drive' : 'Sync samples'
  if (mode === 'demo') el('intro').textContent = 'Offline preview uses keyword matches and shows original excerpts. No AI model is running.'
  if (!health.source_configured) el('progress').textContent = 'Set the folder ID and credentials path in .env, then restart.'
  else if (health.status !== 'ok') el('progress').textContent = health.ollama.reachable ?
    'Missing models — '+health.ollama.missing.join(', ') : 'Start Ollama to sync and ask questions.'
  const job = await api('/sync-status')
  if (job.status === 'running') await sync(true)
  else if (!documents.length && mode === 'demo') await sync()
}
init().catch(e => { el('message').textContent = e.message })
