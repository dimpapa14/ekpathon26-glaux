// Boxes measured on the 600 × 400 reference previews. Uploads use locations from analysis.
const samples = {
  'pendulum.jpg': [
    ['Απλό εκκρεμές', 40, 53, 330, 106], ['Μικρές ταλαντώσεις', 40, 139, 340, 181],
    ['T = 2π √(ℓ/g)', 61, 199, 282, 301], ['θ', 438, 122, 455, 146],
    ['ℓ', 489, 143, 508, 173], ['m', 535, 244, 561, 267],
  ],
  'derivative.jpg': [
    ['Παράγωγος συνάρτησης', 129, 7, 475, 46], ['f(x) = x²', 217, 59, 354, 96],
    ['f′(x) = 2x', 217, 99, 354, 136], ['f′(1) = 2', 217, 139, 341, 174],
    ['y', 280, 182, 297, 206], ['x', 413, 348, 432, 367],
  ],
};

export function boardRegions(note, page) {
  if (page !== note.page) return [];
  if (note.regions?.length || !note.sample) return note.regions || [];
  return (samples[note.filename] || []).map(([text, x, y, right, bottom]) =>
    ({text, left: x / 600, top: y / 400, right: right / 600, bottom: bottom / 400}));
}

const isEquation = text => /[=≈≤≥]/u.test(text);

export function readingRegions(note, page) {
  const recognized = boardRegions(note, page);
  if (!recognized.length) {
    const text = page === note.page ? note.transcription?.trim() : '';
    return text ? [{text}] : [];
  }

  const groups = [];
  let previous;
  for (const region of recognized) {
    const group = groups[groups.length - 1];
    const height = region.bottom - region.top;
    const previousHeight = previous ? previous.bottom - previous.top : 0;
    const similarHeight = previous && Math.min(height, previousHeight) >= Math.max(height, previousHeight) * .5;
    const gap = previous ? region.top - previous.bottom : Infinity;
    const overlap = previous ? Math.min(region.right, previous.right) - Math.max(region.left, previous.left) : 0;
    const sameLine = similarHeight && overlap <= 0 && region.left >= previous.right
      && region.left - previous.right <= .025
      && Math.abs(region.top - previous.top) <= Math.min(height, previousHeight) * .45;
    const adjacentLine = similarHeight && gap >= -.01 && gap <= Math.min(.085, previousHeight * .85)
      && overlap >= Math.min(region.right - region.left, previous.right - previous.left) * .65
      && Math.abs(region.left - previous.left) <= .055
      && !isEquation(region.text) && !isEquation(group.text)
      && region.text.trim().length > 2 && previous.text.trim().length > 2;
    const separator = sameLine ? ' ' : '\n';
    if ((sameLine || adjacentLine) && group.text.length + region.text.length <= 360) {
      group.text += separator + region.text;
      group.left = Math.min(group.left, region.left);
      group.top = Math.min(group.top, region.top);
      group.right = Math.max(group.right, region.right);
      group.bottom = Math.max(group.bottom, region.bottom);
    } else {
      groups.push({...region});
    }
    previous = region;
  }
  return groups;
}

export function drawBoard(host, regions, select, textOverlay = false) {
  host.replaceChildren();
  const measure = textOverlay ? document.createElement('canvas').getContext('2d') : null;
  if (measure) measure.font = '600 100px sans-serif';
  for (const [index, {text, left, top, right, bottom}] of regions.entries()) {
    if (left == null) continue;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = textOverlay ? 'board-label board-transcription' : 'board-label';
    if (textOverlay) {
      const lines = text.trim().split(/\n/u);
      button.style.setProperty('--lines', lines.length);
      const width = Math.max(1, ...lines.map(line => measure.measureText(line).width));
      button.style.setProperty('--fit-width', (9700 / width) + 'cqw');
      const label = document.createElement('span');
      label.textContent = lines.join('\n');
      button.append(label);
    }
    button.dataset.region = index;
    button.style.left = left * 100 + '%';
    button.style.top = top * 100 + '%';
    button.style.width = (right - left) * 100 + '%';
    button.style.height = (bottom - top) * 100 + '%';
    button.setAttribute('aria-label', text.replace(/\s+/gu, ' '));
    button.setAttribute('aria-pressed', 'false');
    button.onclick = () => select(index);
    host.append(button);
  }
}

export function showExcerpt(host, image, region) {
  const padding = .015;
  const left = Math.max(0, region.left - padding);
  const top = Math.max(0, region.top - padding);
  const width = Math.min(1, region.right + padding) - left;
  const height = Math.min(1, region.bottom + padding) - top;
  const excerpt = image.cloneNode();
  excerpt.removeAttribute('width');
  excerpt.removeAttribute('height');
  excerpt.alt = 'Απόσπασμα της ενεργής περιοχής';
  host.style.aspectRatio = `${width * image.naturalWidth} / ${height * image.naturalHeight}`;
  excerpt.style.width = `${100 / width}%`;
  excerpt.style.left = `${-100 * left / width}%`;
  excerpt.style.top = `${-100 * top / height}%`;
  host.replaceChildren(excerpt);
}

export function showBoardText(host, text, formulaWords) {
  host.textContent = text;
  if (text.replace(/\s+/gu, '') !== 'T=2π√(ℓ/g)') return;
  const math = document.createElementNS('http://www.w3.org/1998/Math/MathML', 'math');
  if (formulaWords) math.setAttribute('aria-label', formulaWords);
  math.innerHTML = '<mi>T</mi><mo>=</mo><mn>2</mn><mi>π</mi><msqrt><mfrac><mi>ℓ</mi><mi>g</mi></mfrac></msqrt>';
  host.replaceChildren(math);
}
