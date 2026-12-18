// Readies dist/ for GitHub Pages, after `open-slide build` with OPEN_SLIDE_BASE=/<repo>/:
//  - the site root opens the deck instead of the slide list,
//  - 404.html is the app too, so deep links such as /<repo>/s/<deck> load on GitHub Pages,
//  - .nojekyll keeps GitHub from running Jekyll over the files.
// Usage: node scripts/prepare-pages.mjs <base> <deck-id>
import { copyFileSync, readFileSync, writeFileSync } from 'node:fs';

const [base, deck] = process.argv.slice(2);
if (!base?.startsWith('/') || !base.endsWith('/') || !deck) {
  console.error('usage: node scripts/prepare-pages.mjs /<repo>/ <deck-id>');
  process.exit(2);
}
const redirect = `<script>(function(){var b=${JSON.stringify(base)},p=location.pathname;if(p===b||p+"/"===b)history.replaceState(null,"",b+${JSON.stringify(`s/${deck}`)}+location.search+location.hash)})()</script>`;
const html = readFileSync('dist/index.html', 'utf8');
if (!html.includes('<head>')) throw new Error('dist/index.html has no <head>; run open-slide build first');
writeFileSync('dist/index.html', html.replace('<head>', `<head>${redirect}`));
copyFileSync('dist/index.html', 'dist/404.html');
writeFileSync('dist/.nojekyll', '');
console.log(`dist/ ready for GitHub Pages at ${base} (opens s/${deck})`);
