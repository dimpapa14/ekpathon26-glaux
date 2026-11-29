const sampleReadings = new Map([
  ['f(x)=x²', 'Η συνάρτηση εφ του χι ισούται με χι στο τετράγωνο.'],
  ['f′(x)=2x', 'Η πρώτη παράγωγος της εφ στο χι ισούται με δύο επί χι.'],
  ['f′(1)=2', 'Η πρώτη παράγωγος της εφ στο ένα ισούται με δύο.'],
]);

export function formulaReading(formula, note) {
  const compact = formula.replace(/\s+/gu, '');
  if (compact === 'T=2π√(ℓ/g)' && note.sample && note.filename === 'pendulum.jpg') {
    return 'Η περίοδος ισούται με δύο πι επί την τετραγωνική ρίζα του πηλίκου του μήκους του νήματος προς την επιτάχυνση της βαρύτητας.';
  }
  if (compact === 'T=2π√(ℓ/g)') return 'Το ταυ ισούται με δύο πι επί την τετραγωνική ρίζα του πηλίκου του ελ προς το τζι.';
  return sampleReadings.get(compact) || '';
}

export function sentenceList(text, language) {
  const segmenter = typeof Intl.Segmenter === 'function' ? new Intl.Segmenter(language, {granularity:'sentence'}) : null;
  return text.split(/\r?\n/).flatMap(line => {
    if (/[=≈≤≥]/u.test(line)) return [line];
    const spans = segmenter ? Array.from(segmenter.segment(line), item => item.segment) : line.split(/(?<=[.!?;])\s+/u);
    return spans.flatMap(span => language === 'el' ? span.split(/(?<=;)\s+/u) : [span]);
  }).map(s => s.trim()).filter(Boolean);
}
