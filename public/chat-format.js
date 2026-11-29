import './assets/markdown-it/markdown-it.min.js';
import temml from './assets/temml/temml.mjs';

const markdown = globalThis.markdownit('zero', { html: false }).enable([
  'paragraph', 'list', 'emphasis', 'backticks', 'escape', 'newline',
]);
const delimiters = [['\\[', '\\]', true], ['\\(', '\\)', false], ['$$', '$$', true], ['$', '$', false]];

markdown.inline.ruler.before('escape', 'formula', (state, silent) => {
  const start = state.pos;
  const delimiter = delimiters.find(([open]) => state.src.startsWith(open, start));
  if (!delimiter) return false;
  const [open, close, display] = delimiter;
  const end = state.src.indexOf(close, start + open.length);
  if (end < 0 || end + close.length > state.posMax) return false;
  const source = state.src.slice(start + open.length, end);
  if (!source.trim() || (open === '$' && (/^\s|\s$|\n/.test(source)))) return false;
  if (!silent) {
    const token = state.push('formula', '', 0);
    token.content = source.trim();
    token.meta = { display };
  }
  state.pos = end + close.length;
  return true;
});

markdown.renderer.rules.formula = (tokens, index) => {
  const { content, meta } = tokens[index];
  try {
    const math = temml.renderToString(content, {
      displayMode: meta.display, trust: false, throwOnError: true, maxExpand: 300,
    });
    return meta.display ? '<span class="chat-equation">' + math + '</span>' : math;
  } catch {
    return markdown.utils.escapeHtml(content);
  }
};

export function renderChatTurn(question, answer) {
  const turn = document.createElement('div');
  turn.className = 'chat-turn';
  for (const [name, isAnswer] of [['Εσύ', false], ['Βοηθός AI', true]]) {
    const message = document.createElement('div');
    message.className = isAnswer ? 'chat-answer' : 'chat-user';
    const speaker = document.createElement('strong');
    speaker.textContent = name;
    const body = document.createElement('div');
    if (isAnswer) body.innerHTML = markdown.render(answer);
    else body.textContent = question;
    message.append(speaker, body);
    turn.append(message);
  }
  return turn;
}
